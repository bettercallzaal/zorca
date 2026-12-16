#!/usr/bin/env python3
"""Run one bounded command under a local exclusive lease.

This helper is not attached to a schedule. The lock is held by the runner and
inherited by the child, so a restarted runner cannot overlap a surviving child.
Each acquisition increments an atomic generation that downstream writes can
check with `is-current` before committing results.
"""
import argparse
import datetime
import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import uuid

BUSY = 75
TIMED_OUT = 124


class LeaseError(Exception):
    pass


def read_state(path):
    try:
        with open(path, encoding="utf-8") as stream:
            value = json.load(stream)
    except FileNotFoundError:
        return {"generation": 0}
    except (OSError, ValueError) as error:
        raise LeaseError("lease state unreadable: %s" % type(error).__name__)
    if (not isinstance(value, dict) or isinstance(value.get("generation"), bool)
            or not isinstance(value.get("generation"), int) or value["generation"] < 0):
        raise LeaseError("lease state has invalid generation")
    if value["generation"] and (not isinstance(value.get("run_id"), str) or not value["run_id"]):
        raise LeaseError("lease state has no fencing token")
    return value


def write_state(path, state):
    parent = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(parent):
        raise LeaseError("lease state directory does not exist")
    name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=parent,
                                         prefix=".lease-", delete=False) as stream:
            name = stream.name
            json.dump(state, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    except OSError as error:
        if name and os.path.exists(name):
            os.unlink(name)
        raise LeaseError("cannot write lease state: %s" % type(error).__name__)


def is_current(path, generation, run_id):
    if not isinstance(run_id, str) or not run_id:
        return False
    try:
        state = read_state(path)
    except LeaseError:
        return False
    return state.get("generation") == generation and state.get("run_id") == run_id


def group_exists(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def terminate_group(process, grace_seconds=2):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        process.wait()
        return

    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        process.poll()  # reap the group leader before checking for descendants
        if not group_exists(process.pid):
            process.wait()
            return
        time.sleep(min(0.02, max(0, deadline - time.monotonic())))

    # The leader may exit on SIGTERM while a descendant ignores it. Keep the
    # lease until the whole process group is gone, then escalate if necessary.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()
    deadline = time.monotonic() + 1
    while group_exists(process.pid) and time.monotonic() < deadline:
        time.sleep(0.02)


def paths_alias(first, second):
    """True when two path spellings resolve to the same filesystem object."""
    if os.path.realpath(first) == os.path.realpath(second):
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def run_once(lock_path, state_path, timeout_seconds, command):
    if timeout_seconds <= 0:
        raise LeaseError("timeout must be positive")
    if not command:
        raise LeaseError("command is required after --")
    if paths_alias(lock_path, state_path):
        raise LeaseError("lease lock and state paths must be different files")
    parent = os.path.dirname(os.path.abspath(lock_path))
    if not os.path.isdir(parent):
        raise LeaseError("lease lock directory does not exist")

    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("LEASE BUSY: another execution holds the lock", file=sys.stderr)
            return BUSY

        previous = read_state(state_path)
        generation = previous["generation"] + 1
        run_id = uuid.uuid4().hex
        state = {"generation": generation, "run_id": run_id,
                 "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                 "pid": os.getpid()}
        write_state(state_path, state)

        env = os.environ.copy()
        env["ZORCA_RUN_ID"] = run_id
        env["ZORCA_RUN_GENERATION"] = str(generation)
        env["ZORCA_LEASE_FD"] = str(lock_fd)
        try:
            process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                       start_new_session=True, pass_fds=(lock_fd,))
        except OSError as error:
            print("LEASE ERROR: command could not start (%s)" % type(error).__name__, file=sys.stderr)
            return 127
        deadline = time.monotonic() + timeout_seconds
        interrupted = {"signal": None}
        old_handlers = {}

        class RunInterrupted(Exception):
            pass

        def handle_signal(signum, _frame):
            interrupted["signal"] = signum
            terminate_group(process)
            raise RunInterrupted()

        try:
            for sig in (signal.SIGTERM, signal.SIGINT):
                old_handlers[sig] = signal.signal(sig, handle_signal)
            try:
                code = process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                terminate_group(process)
                print("LEASE TIMEOUT: generation %d exceeded %ss" % (generation, timeout_seconds), file=sys.stderr)
                return TIMED_OUT
            # The command may have left a background subprocess in its process
            # group. Keep the lease until that group exits or the same deadline
            # expires; then terminate the remainder before releasing the lock.
            while group_exists(process.pid) and time.monotonic() < deadline:
                time.sleep(min(0.02, max(0, deadline - time.monotonic())))
            if group_exists(process.pid):
                terminate_group(process)
                print("LEASE TIMEOUT: descendants remained after generation %d" % generation, file=sys.stderr)
                return TIMED_OUT
        except RunInterrupted:
            print("LEASE INTERRUPTED: process group stopped for generation %d" % generation, file=sys.stderr)
            return 128 + int(interrupted["signal"] or signal.SIGTERM)
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)
        print(json.dumps({"run_id": run_id, "generation": generation, "exit_code": code}, sort_keys=True))
        return code
    finally:
        os.close(lock_fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock-file")
    parser.add_argument("--state-file")
    parser.add_argument("--timeout-seconds", type=float)
    parser.add_argument("--is-current", type=int, metavar="GENERATION")
    parser.add_argument("--run-id", help="fencing token emitted by the run")
    args, command = parser.parse_known_args(argv)
    if args.is_current is not None:
        if not args.state_file or not args.run_id:
            parser.error("--is-current requires --state-file and --run-id")
        return 0 if is_current(args.state_file, args.is_current, args.run_id) else 1
    if not args.lock_file or not args.state_file or args.timeout_seconds is None:
        parser.error("--lock-file, --state-file and --timeout-seconds are required")
    if not command or command[0] != "--":
        parser.error("the command must follow --")
    command = command[1:]
    try:
        return run_once(args.lock_file, args.state_file, args.timeout_seconds, command)
    except LeaseError as error:
        print("LEASE ERROR: %s" % error, file=sys.stderr)
        return 2
    except OSError as error:
        print("LEASE ERROR: %s" % type(error).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
