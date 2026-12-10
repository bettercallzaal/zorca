#!/usr/bin/env python3
"""Tests for scripts/orec-read. Standard library only, no network.

Run from the repo root:  python3 -m unittest scripts/test_orec_read.py -v

The RPC is a fake opener that answers by selector; nothing leaves the machine.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def _load():
    loader = importlib.machinery.SourceFileLoader("orec_read", os.path.join(HERE, "orec-read"))
    spec = importlib.util.spec_from_loader("orec_read", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


O = _load()
PROP = "0x" + "ab" * 32


def w(n):
    return "0x" + format(n, "064x")


class FakeResp:
    def __init__(self, doc):
        self.doc = doc

    def read(self):
        return json.dumps(self.doc).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_opener(table, head=1000, logs=None, fail=None):
    """table maps a selector to the eth_call result string."""
    def opener(req, timeout=None):
        assert timeout, "every network call must carry a timeout"
        if fail:
            raise OSError(fail)
        body = json.loads(req.data.decode())
        m = body["method"]
        if m == "eth_blockNumber":
            return FakeResp({"result": hex(head)})
        if m == "eth_getLogs":
            return FakeResp({"result": logs or []})
        data = body["params"][0]["data"]
        return FakeResp({"result": table[data[:10]]})
    return opener


BASE = {
    O.SEL["voteLen"]: w(259200),
    O.SEL["vetoLen"]: w(259200),
    O.SEL["minWeight"]: w(1000),
    O.SEL["proposalExists"]: w(1),
    O.SEL["proposals"]: w(1000000) + w(5000)[2:] + w(0)[2:],
    O.SEL["getStage"]: w(0),
    O.SEL["getVoteStatus"]: w(0),
}


def run(argv, opener):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = O.main(argv, opener=opener, out=out)
    return rc, out.getvalue(), err.getvalue()


class OrecRead(unittest.TestCase):
    def test_selectors_are_the_documented_ones(self):
        self.assertEqual(O.SEL["voteLen"], "0xcb156a4a")
        self.assertEqual(O.SEL["proposals"], "0x32ed5b12")

    def test_proposal_state_and_executable_time(self):
        rc, out, _ = run([PROP, "--json"], make_opener(BASE))
        self.assertEqual(rc, 0)
        p = json.loads(out)["proposal"]
        self.assertEqual(p["stage"], "Voting")
        self.assertEqual(p["voteStatus"], "Passing")
        self.assertEqual(p["yesWeight"], 5000)
        self.assertEqual(p["executableAt"], 1000000 + 259200 * 2)

    def test_passed_status_name(self):
        t = dict(BASE)
        t[O.SEL["getStage"]] = w(2)
        t[O.SEL["getVoteStatus"]] = w(2)
        rc, out, _ = run([PROP], make_opener(t))
        self.assertEqual(rc, 0)
        self.assertIn("stage Execution, status Passed", out)

    def test_missing_proposal_exits_4(self):
        t = dict(BASE)
        t[O.SEL["proposalExists"]] = w(0)
        rc, out, _ = run([PROP], make_opener(t))
        self.assertEqual(rc, 4)
        self.assertIn("does not exist", out)

    def test_unreachable_rpc_is_loud_not_zero(self):
        rc, out, err = run([PROP], make_opener(BASE, fail="boom"))
        self.assertEqual(rc, 3)
        self.assertEqual(out, "")
        self.assertIn("COULD NOT READ", err)

    def test_empty_eth_call_is_not_a_zero_state(self):
        t = dict(BASE)
        t[O.SEL["voteLen"]] = "0x"
        rc, out, err = run([PROP], make_opener(t))
        self.assertEqual(rc, 3)
        self.assertEqual(out, "")

    def test_rpc_error_object_is_loud(self):
        def opener(req, timeout=None):
            return FakeResp({"error": {"code": -32614, "message": "limited"}})
        rc, out, err = run([PROP], opener)
        self.assertEqual(rc, 3)

    def test_bad_prop_id_exits_2(self):
        rc, _, err = run(["0x1234"], make_opener(BASE))
        self.assertEqual(rc, 2)

    def test_recent_lists_proposals_deduped(self):
        logs = [{"blockNumber": hex(10), "topics": [O.CREATED_TOPIC, PROP]},
                {"blockNumber": hex(20), "topics": [O.CREATED_TOPIC, PROP]}]
        rc, out, _ = run([], make_opener(BASE, head=5000, logs=logs))
        self.assertEqual(rc, 0)
        self.assertIn("proposals in last ~7 days: 1", out)
        self.assertIn(PROP, out)


if __name__ == "__main__":
    unittest.main()
