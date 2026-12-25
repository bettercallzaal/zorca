#!/usr/bin/env python3
"""Offline tests: a fake gh, fake pages, a fake camera and a fake clock."""

import io
import json
import os
import sys
import socket
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aftermerge  # noqa: E402
import zaalcheck  # noqa: E402

REPO = "o/site"
SITES = {REPO: ["site.example"]}
SHA = "a" * 40
MERGED = "2026-12-24T12:00:00Z"
START = aftermerge.epoch(MERGED) + 60


def block(**over):
    f = {"Visible": "yes", "Sensitive": "no", "Page": "https://site.example/fractal",
         "Preview path": "/fractal", "Before": "No meeting number", "After": "Meeting number shows",
         "Exact spot": "Next Fractal box", "Spot selector": "none", "Proof text": "meeting 127",
         "User test": "Read the box", "Admin test": "none", "Order": "ORD-2574"}
    f.update({k.replace("_", " "): v for k, v in over.items()})
    return "Words\n\n## Zaal check\n" + "\n".join(f"{k}: {v}" for k, v in f.items()) + "\n\n## Other\n"


def pr(number=1, body=None, files=("app/page.tsx",)):
    return {"number": number, "title": f"PR {number}", "body": block() if body is None else body,
            "mergedAt": MERGED, "mergeCommit": {"oid": SHA}, "url": f"https://github.com/o/site/pull/{number}",
            "files": [{"path": p} for p in files], "baseRefName": "main"}


class Fake:
    def __init__(self):
        self.prs = [pr()]
        self.visibility = "PUBLIC"
        self.deploy = "success"
        self.page = "<p>Next Fractal &middot; <b>meeting</b> 127</p>"
        self.status = 200
        self.final = None
        self.version = None
        self.compare = "behind"
        self.clock = START
        self.shots = True
        self.broken_gh = False
        self.fetched = []
        self.after_scripts = ""

    def gh(self, args):
        if self.broken_gh:
            raise aftermerge.ReadError("gh: no sign-in")
        if args[:2] == ["repo", "view"]:
            return {"visibility": self.visibility, "defaultBranchRef": {"name": "main"}}
        if args[:2] == ["pr", "list"]:
            return self.prs
        path = args[1]
        if "/statuses" in path:
            return [{"state": self.deploy}]
        if "/deployments?" in path:
            return [] if self.deploy is None else [{"id": 7}]
        if "/compare/" in path:
            return {"status": self.compare}
        raise AssertionError(args)

    def get(self, url):
        self.fetched.append(url)
        if "version.json" in url:
            return (200, url, json.dumps({"sha": self.version})) if self.version else (404, url, "")
        return self.status, self.final or url, self.page

    def shot(self, url, out):
        if not self.shots:
            return False
        with open(out, "wb") as f:
            f.write(self.page.encode())
        return True

    def rendered(self, url):
        return self.after_scripts

    def sleep(self, seconds):
        self.clock += seconds


class Block(unittest.TestCase):
    def check(self, body):
        return zaalcheck.problems(zaalcheck.parse(body), REPO, SITES)

    def test_full_block_is_ready(self):
        self.assertEqual(self.check(block()), [])

    def test_not_visible_needs_three_lines(self):
        self.assertEqual(self.check("## Zaal check\nVisible: no\nSensitive: no\nOrder: ORD-1\n"), [])

    def test_missing_block_and_empty_line(self):
        self.assertTrue(self.check("nothing here"))
        self.assertIn("missing or empty: proof text", self.check(block(Proof_text="")))

    def test_unfilled_template_is_not_ready(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "zaal-check.md"), encoding="utf-8") as f:
            self.assertTrue(self.check(f.read()))

    def test_long_line_and_bad_page(self):
        self.assertTrue(self.check(block(After="one two three four five six seven eight nine ten eleven twelve")))
        for bad in ("http://site.example/a", "https://evil.example/", "https://site.example@evil.example/",
                    "https://site.example:8443/", "file:///etc/passwd"):
            self.assertTrue(self.check(block(Page=bad)), bad)


    def test_card_text_takes_no_address_or_shell_characters(self):
        for bad in ("see https://evil.example", "www.evil.example", "run $(id)", "run `id`",
                    'say "hi"', "it's new", "end \\"):
            for key in ("Before", "After", "Exact_spot", "User_test", "Admin_test"):
                self.assertTrue(self.check(block(**{key: bad})), f"{key}: {bad}")
        self.assertTrue(self.check(block(Page="https://site.example/$(id)")))

    def test_clean_removes_addresses_and_shell_characters(self):
        self.assertEqual(zaalcheck.clean('Fix $(id) `x` "y" https://evil.example/a'),
                         "Fix (id) x y (link removed)")


class BareAddresses(unittest.TestCase):
    def test_bare_addresses_are_refused_and_cut(self):
        for text in ("go to evil.com/login", "open bit.ly/abc", "t.me/evilbot", "[like](evil.com)",
                     "//evil.com/x", "noreply@evil.com", "see Evil.COM", "evil.com:8080/a", "//localhost/x"):
            self.assertTrue(zaalcheck.ADDRESS.search(text), text)
            self.assertNotRegex(zaalcheck.clean(text).lower(), r"evil|bit\.ly|localhost|login|abc", text)

    def test_ordinary_words_stay(self):
        for text in ("Version 1.2 shows", "Costs 3.50 now", "The button is green. It works.",
                     "e.g. the second row", "Yes/no is on the left // right side"):
            self.assertFalse(zaalcheck.ADDRESS.search(text), text)


class Paths(unittest.TestCase):
    def test_sensitive_paths(self):
        for path in ("lib/session.ts", "lib/oauth.ts", "middleware.ts", "lib/keys.ts", "app/api/wallet/send.ts",
                     "pages/api/pay.ts", "app/pay-thanks.tsx", "app/admin/page.tsx", "db/schema.sql",
                     "contracts/Respect.sol", "private/data.json"):
            self.assertTrue(aftermerge.sensitive_path(path), path)
        for path in ("app/page.tsx", "app/payload.ts", "docs/keyboard.md"):
            self.assertFalse(aftermerge.sensitive_path(path), path)


class RealNames(unittest.TestCase):
    def test_names_from_a_real_repo(self):
        for path in ("src/app/_components/WalletSignIn.tsx", "src/app/_components/AdminSignIn.tsx",
                     "src/app/_components/AdminTools.tsx", "src/app/_components/AdminSettingsPanel.tsx",
                     "src/app/_components/HeaderAuth.tsx", "src/lib/farcaster-auth.ts", "src/lib/siwe.ts",
                     "src/lib/poidh/owner-wallets.ts", "src/app/api/hypersnap/signer/route.ts",
                     "src/lib/useOAuth.ts", "src/components/LogInButton.tsx"):
            self.assertTrue(aftermerge.sensitive_path(path), path)

    def test_look_alikes_stay_ordinary(self):
        for path in ("authors/page.tsx", "src/AuthorCard.tsx", "src/Keyboard.tsx", "src/designSystem.ts",
                     "src/PayloadView.tsx"):
            self.assertFalse(aftermerge.sensitive_path(path), path)


class Fetch(unittest.TestCase):
    def serve(self, reply):
        server = socket.create_server(("127.0.0.1", 0))

        def answer():
            conn, _ = server.accept()
            with conn:
                conn.recv(4096)
                conn.sendall(reply)

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        try:
            return aftermerge.fetch(f"http://127.0.0.1:{server.getsockname()[1]}/")
        finally:
            thread.join(5)
            server.close()

    def test_cut_off_replies_are_a_failed_read(self):
        short = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\nConnection: close\r\n\r\nhalf"
        chunked = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n64\r\nhalf"
        for reply in (short, chunked):
            self.assertEqual(self.serve(reply)[0], 0, reply)
        whole = b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\nfull"
        self.assertEqual(self.serve(whole)[::2], (200, "full"))


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = Fake()

    def tearDown(self):
        self.runner.db.close()
        self.tmp.cleanup()

    def run_once(self, wait=900):
        f = self.fake
        if hasattr(self, "runner"):
            self.runner.db.close()
        self.runner = aftermerge.Runner(self.tmp.name, SITES, f.gh, f.get, f.shot, lambda: f.clock, f.sleep,
                                        f.rendered)
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.code = self.runner.run(wait=wait)
        return out.getvalue()

    def cards(self):
        d = os.path.join(self.tmp.name, "cards")
        out = {}
        for name in sorted(os.listdir(d)):
            if name.endswith(".md"):
                with open(os.path.join(d, name), encoding="utf-8") as fh:
                    out[name] = fh.read()
        return out

    def state(self, number=1):
        return self.runner.rows("number=?", (number,))[0]["state"]

    def test_live_merge_writes_one_card_once(self):
        self.run_once()
        self.run_once()
        (name, text), = self.cards().items()
        self.assertIn("-look", name)
        self.assertEqual(text.split("\n")[:3],
                         ["Meeting number shows", "https://site.example/fractal", "Read the box"])
        self.assertIn("live, commit not proven", text)
        self.assertIn("[Like it]  [Not right]", text)
        self.assertEqual(self.state(), "card")
        with open(os.path.join(self.tmp.name, "cards", name[:-3] + ".json"), encoding="utf-8") as fh:
            handoff = json.load(fh)
        self.assertEqual(handoff["options"], ["Like it", "Not right"])
        self.assertNotIn(self.tmp.name, handoff["text"])

    def test_two_merges_on_one_site_make_one_card(self):
        self.fake.prs = [pr(1), pr(2)]
        self.run_once()
        self.assertEqual(len(self.cards()), 1)

    def test_waits_then_keeps_the_before_picture(self):
        self.fake.deploy, self.fake.page = "pending", "old words"

        def sleep(seconds):
            self.fake.clock += seconds
            self.fake.deploy, self.fake.page = "success", "meeting 127"

        self.fake.sleep = sleep
        self.run_once()
        text, = self.cards().values()
        line = [l for l in text.split("\n") if l.startswith("Before picture: ")][0]
        with open(line.split(": ", 1)[1], "rb") as fh:
            self.assertEqual(fh.read(), b"old words")

    def test_build_failure_is_broken_with_no_like_button(self):
        self.fake.deploy = "failure"
        self.run_once()
        text, = self.cards().values()
        self.assertIn("BROKEN after merge", text)
        self.assertNotIn("Like it", text)

    def test_page_down_and_login_redirect_are_broken(self):
        self.fake.final = "https://vercel.com/login"
        self.run_once()
        self.assertEqual(self.state(), "broken")

    def test_unreachable_page_waits_instead_of_saying_broken(self):
        self.fake.status = 0
        self.run_once(wait=0)
        self.assertEqual(self.state(), "waiting")

    def test_one_server_error_is_looked_at_again(self):
        answers = [503, 200]
        real = self.fake.get

        def get(url):
            if "version.json" not in url:
                self.fake.status = answers.pop(0) if answers else 200
            return real(url)

        self.fake.get = get
        self.run_once(wait=0)
        self.assertEqual(self.state(), "card")

    def test_two_server_errors_are_broken(self):
        self.fake.status = 503
        self.run_once(wait=0)
        self.assertEqual(self.state(), "broken")
        self.assertEqual(len(self.fake.fetched), 2)

    def test_100_files_are_checked_by_hand(self):
        self.fake.prs = [pr(files=[f"app/p{i}.tsx" for i in range(100)])]
        self.run_once()
        self.assertEqual(self.state(), "one_at_a_time")

    def test_stuck_is_said_once_then_the_look_card_follows(self):
        self.fake.page = "old words"
        self.run_once()
        self.assertEqual(self.state(), "stuck")
        self.run_once()
        self.assertEqual(len(self.cards()), 1)
        self.fake.page = "meeting 127"
        self.run_once()
        self.assertEqual(self.state(), "card")
        self.assertEqual(len(self.cards()), 2)

    def test_text_only_inside_a_script_does_not_count(self):
        self.fake.page = "<script>var a='meeting 127'</script>"
        self.run_once(wait=0)
        self.assertEqual(self.state(), "waiting")
        self.assertEqual(self.cards(), {})

    def test_text_added_by_scripts_counts(self):
        self.fake.page, self.fake.after_scripts = "<p>old words</p>", "<p>meeting 127</p>"
        self.run_once()
        self.assertEqual(self.state(), "card")

    def test_version_json(self):
        self.fake.version = "b" * 40
        self.run_once(wait=0)
        self.assertEqual(self.state(), "waiting")
        self.fake.compare = "ahead"
        self.run_once()
        self.assertIn("live, commit matches", list(self.cards().values())[0])

    def test_no_deployment_record(self):
        self.fake.deploy = None
        self.run_once()
        self.assertIn("no deployment record", list(self.cards().values())[0])
        self.assertGreaterEqual(self.fake.clock, START + 240)

    def test_picture_failure_still_writes_the_card(self):
        self.fake.shots = False
        self.run_once()
        self.assertIn("After picture (top of the page): no picture", list(self.cards().values())[0])

    def test_quiet_kinds_write_no_card_and_fetch_nothing(self):
        self.fake.prs = [pr(1, "## Zaal check\nVisible: no\nSensitive: no\nOrder: ORD-1"),
                         pr(2, "no block"), pr(3, block(Sensitive="money")),
                         pr(4, files=("app/auth/route.ts",))]
        out = self.run_once()
        self.assertEqual([self.state(n) for n in (1, 2, 3, 4)],
                         ["nothing_to_see", "not_ready", "one_at_a_time", "one_at_a_time"])
        self.assertEqual(self.cards(), {})
        self.assertEqual(self.fake.fetched, [])
        self.assertIn("not ready, no card: o/site#2", out)

    def test_block_added_later_is_picked_up(self):
        self.fake.prs = [pr(1, "no block")]
        self.run_once()
        self.fake.prs = [pr(1)]
        self.run_once()
        self.assertEqual(self.state(), "card")

    def test_private_repo_is_skipped(self):
        self.fake.visibility = "PRIVATE"
        self.run_once()
        self.assertEqual(self.runner.rows(), [])

    def test_gh_failure_is_loud(self):
        self.fake.broken_gh = True
        out = self.run_once()
        self.assertEqual(self.code, 2)
        self.assertIn("COULD NOT READ", out)

    def test_answer_survives_a_later_run(self):
        self.run_once()
        self.runner.save(REPO, 1, "not_right", words="too small")
        self.run_once()
        self.assertEqual(self.state(), "not_right")
        self.assertEqual(len(self.cards()), 1)

    def later(self, days):
        self.fake.clock += days * 86400

    def test_a_row_that_cannot_be_checked_stops_holding_up_runs(self):
        self.fake.version = "f" * 40
        real = self.fake.gh

        def gh(args):
            if args[0] == "api" and "/compare/" in args[1]:
                raise aftermerge.ReadError("404")
            return real(args)

        self.fake.gh = gh
        self.run_once()
        self.assertEqual(self.state(), "waiting")
        before = self.fake.clock
        self.run_once()
        self.assertEqual(self.fake.clock, before)

    def test_an_old_row_is_given_up(self):
        self.fake.status = 0
        self.run_once()
        self.later(4)
        out = self.run_once()
        self.assertEqual(self.state(), "gave_up")
        self.assertIn("given up", out)
        asked = len(self.fake.fetched)
        self.run_once()
        self.assertEqual(len(self.fake.fetched), asked)

    def test_a_row_can_be_dismissed_by_hand(self):
        self.fake.status = 0
        self.run_once()
        self.runner.db.close()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(aftermerge.main(["--home", self.tmp.name, "mark", REPO, "1", "dismiss"]), 0)
        self.run_once()
        self.assertEqual(self.state(), "dismissed")

    def test_a_merge_into_a_side_branch_is_ignored(self):
        self.fake.prs[0]["baseRefName"] = "stack/one"
        self.run_once()
        self.assertEqual(self.cards(), {})
        self.assertEqual(self.runner.rows(), [])

    def test_a_refused_check_is_not_broken(self):
        for code in (401, 403, 429):
            self.fake.status = code
            self.run_once(wait=0)
            self.assertEqual(self.state(), "waiting", code)

    def test_no_before_picture_without_having_seen_the_old_page(self):
        self.fake.status = 0
        self.run_once(wait=0)
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "pictures")), [])


    def test_a_comment_inside_a_word_does_not_split_it(self):
        self.fake.prs = [pr(1, block(Proof_text="Fractal #127"))]
        self.fake.page = "<p>Next Fractal #<!-- -->127</p>"
        self.run_once()
        self.assertEqual(self.state(), "card")

    def test_two_neighbouring_spans_still_read_as_two_words(self):
        self.fake.prs = [pr(1, block(Proof_text="Fractal #127"))]
        self.fake.page = "<span>Next Fractal</span><span>#127</span>"
        self.run_once()
        self.assertEqual(self.state(), "card")

    def test_a_look_that_saw_nothing_writes_no_card(self):
        for code in (0, 429):
            self.fake.clock = START + 6 * 3600
            self.fake.status = code
            self.run_once()
            self.assertEqual((self.state(), self.cards()), ("waiting", {}), code)
        self.fake.broken_gh, real = False, self.fake.gh
        self.fake.gh = lambda args: (_ for _ in ()).throw(aftermerge.ReadError("502")) \
            if "/deployments?" in args[-1] else real(args)
        self.run_once()
        self.assertEqual((self.state(), self.cards()), ("waiting", {}))

    def test_a_new_page_still_building_is_not_broken(self):
        self.fake.deploy = None
        self.fake.status = 404
        self.fake.clock = START + 300
        self.run_once(wait=0)
        self.assertEqual(self.state(), "waiting")
        self.fake.status = 200
        self.run_once()
        self.assertEqual(self.state(), "card")


class Seventh(unittest.TestCase):
    def test_text_of_neighbouring_elements_is_not_glued(self):
        page = "<ul><li>Line one</li><li>Line two</li></ul><p><b>meeting 127</b>.</p>"
        self.assertEqual(aftermerge.visible_text(page), "Line one Line two meeting 127.")

    def test_proof_text_across_or_inside_inline_tags(self):
        for proof, page in (("Fractal #127", "<span>Next Fractal</span><span>#127</span>"),
                            ("Votes 12", "<strong>Votes</strong><strong>12</strong>"),
                            ("ZAOstock", "ZAO<span>stock</span>")):
            self.assertTrue(aftermerge.shows(proof, page), page)
        self.assertFalse(aftermerge.shows("Fractal #128", "<span>Next Fractal</span><span>#127</span>"))

    def test_more_sensitive_names(self):
        for path in ("src/lib/password.ts", "lib/api-token.ts", "src/credentials.ts", "lib/cookies.ts",
                     "lib/jwt.ts", "api/stripe/route.ts", "api/webhook/route.ts", "lib/permissions.ts",
                     "lib/userRole.ts", "db/rls.ts", ".github/workflows/ci.yml"):
            self.assertTrue(aftermerge.sensitive_path(path), path)

    def test_the_check_needs_the_repo(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            zaalcheck.main(["--body-file", "nothing.md"])


class Lock(unittest.TestCase):
    def test_one_run_at_a_time(self):
        with tempfile.TemporaryDirectory() as d:
            first = aftermerge.lock(d)
            self.assertIsNone(aftermerge.lock(d))
            first.close()
            second = aftermerge.lock(d)
            self.assertIsNotNone(second)
            second.close()


if __name__ == "__main__":
    unittest.main()
