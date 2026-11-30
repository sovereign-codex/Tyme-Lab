"""Linux process-group cleanup checks with disposable synthetic processes."""
import ctypes
from importlib import util
import json
import os
from pathlib import Path
import select
import signal
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SPEC = util.spec_from_file_location("chassis_probe", ROOT / "compatibility/forge_return/chassis_probe.py")
PROBE = util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)

# Only the supervisor sees these fixtures. The pinned workload and its seccomp
# policy are untouched. The descendant stays in the new session's process group.
DESCENDANT = """
import os, signal, sys
if sys.argv[1] == "normal":
    os.close(0)
    os.close(1)
    os.close(2)
os.write(int(sys.argv[2]), b"1")
signal.alarm(10)
while True:
    signal.pause()
"""
LEADER = """
import os, pathlib, signal, subprocess, sys
mode, identity, descendant_code = sys.argv[1:]
signal.alarm(10)
ready_read, ready_write = os.pipe()
child = subprocess.Popen([sys.executable, "-I", "-S", "-c", descendant_code, mode, str(ready_write)],
                         pass_fds=(ready_write,))
os.close(ready_write)
assert os.read(ready_read, 1) == b"1"
temporary = pathlib.Path(identity).with_suffix(".tmp")
temporary.write_text(f"{os.getpid()} {child.pid} {os.getpgrp()}\\n")
os.replace(temporary, identity)
if mode == "output":
    os.write(1, b"x" * 65536)
if mode in {"timeout", "output"}:
    while True:
        signal.pause()
"""


class CleanupCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Let the isolated test runner reap the orphan after recording SIGKILL.
        # A zombie under an unrelated init process is not evidence of a survivor.
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0) != 0:  # Linux PR_SET_CHILD_SUBREAPER
            raise OSError(ctypes.get_errno(), "PR_SET_CHILD_SUBREAPER")

    def exercise(self, mode, reason):
        with TemporaryDirectory(prefix="chassis-cleanup-") as folder:
            identity = Path(folder) / "members"
            observations = {}
            killpg = os.killpg
            member_reaped = False

            def observe_cleanup(group, sig):
                try:
                    leader, member, declared_group = map(int, identity.read_text().split())
                    observations.update(leader=leader, member=member, declared_group=declared_group,
                                        signalled_group=group, signal=sig)
                    observations["member_still_in_group"] = os.getpgid(member) == group
                    observations["leader_state"] = self.process_state(leader)
                    observations["member_state"] = self.process_state(member)
                finally:
                    killpg(group, sig)

            try:
                with patch.object(PROBE.os, "killpg", side_effect=observe_cleanup):
                    result = PROBE.supervise(
                        [sys.executable, "-I", "-S", "-c", LEADER, mode, str(identity), DESCENDANT],
                        b"", cwd=folder, timeout=2, output_limit=4096)
                self.assertEqual(result["termination_reason"], reason)
                self.assertIsNotNone(result["exit_code"])
                self.assertEqual(observations["leader"], result["pid"])
                self.assertEqual(observations["declared_group"], result["pid"])
                self.assertEqual(observations["signalled_group"], result["pid"])
                self.assertEqual(observations["signal"], signal.SIGKILL)
                self.assertTrue(observations["member_still_in_group"])
                self.assertNotIn(observations["member_state"], {"gone", "Z", "X"})
                if mode in {"normal", "leader-exited"}:
                    self.assertEqual(result["exit_code"], 0)
                    self.assertIn(observations["leader_state"], {"gone", "Z"})
                if mode in {"timeout", "output"}:
                    self.assertEqual(result["exit_code"], -signal.SIGKILL)
                    self.assertNotIn(observations["leader_state"], {"gone", "Z", "X"})
                if mode == "output":
                    self.assertEqual(len(result["stdout"]) + len(result["stderr"]), 4096)
                if mode == "normal":
                    self.assertEqual(observations["leader_state"], "gone")
                if mode == "leader-exited":
                    self.assertEqual(observations["leader_state"], "Z")

                member = observations["member"]
                pidfd = os.pidfd_open(member)
                try:
                    poller = select.poll()
                    poller.register(pidfd, select.POLLIN)
                    self.assertTrue(poller.poll(2000), "Descendant survived the cleanup deadline")
                finally:
                    os.close(pidfd)
                reaped, status = os.waitpid(member, os.WNOHANG)
                member_reaped = reaped == member
                self.assertEqual(reaped, member)
                self.assertTrue(os.WIFSIGNALED(status))
                self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
                self.assertEqual(self.process_state(member), "gone")
                with self.assertRaises(ProcessLookupError):
                    killpg(result["pid"], 0)
                print(json.dumps({"case": mode, "termination_reason": reason,
                                  "leader_exit": result["exit_code"],
                                  "leader_at_cleanup": observations["leader_state"],
                                  "descendant_exit_signal": os.WTERMSIG(status),
                                  "process_group_absent": True}, sort_keys=True), flush=True)
            finally:
                if identity.exists() and not member_reaped:
                    # Drop any disposable descendant left by a failing assertion.
                    _, member, group = map(int, identity.read_text().split())
                    try:
                        if os.getpgid(member) == group:
                            os.kill(member, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline:
                        try:
                            reaped, _ = os.waitpid(member, os.WNOHANG)
                            if reaped:
                                break
                        except ChildProcessError:
                            break
                        time.sleep(0.01)

    @staticmethod
    def process_state(pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[0]
        except FileNotFoundError:
            return "gone"

    def test_normal_completion(self):
        self.exercise("normal", None)

    def test_timeout(self):
        self.exercise("timeout", "wall_timeout")

    def test_output_exhaustion(self):
        self.exercise("output", "output_limit")

    def test_already_exited_leader(self):
        self.exercise("leader-exited", "wall_timeout")


if __name__ == "__main__":
    unittest.main(verbosity=2)
