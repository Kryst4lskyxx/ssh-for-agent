import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "ssh_for_agent/remote.py"


def inspect(op, args):
    return subprocess.run([sys.executable, "-I", "-S", str(HELPER)],
                          input=json.dumps({"operation": op, "args": args}),
                          capture_output=True, text=True, timeout=5)


class ScopedRead(unittest.TestCase):
    def test_regular_file_returns_bounded_content_and_symlinks_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            log = root / "log"
            log.write_bytes(b"x" * 20000)
            reply = inspect("read_file", {"path": str(log)})
            self.assertEqual(reply.returncode, 0, reply.stderr)
            data = json.loads(reply.stdout)
            self.assertTrue(data["truncated"])
            self.assertEqual(data["text"], "x" * 16384)
            (root / "link").symlink_to(root, target_is_directory=True)
            self.assertNotEqual(inspect("read_file", {"path": str(root / "link/log")}).returncode, 0)
            os.mkfifo(root / "pipe")
            self.assertNotEqual(inspect("read_file", {"path": str(root / "pipe")}).returncode, 0)

    def test_missing_journal_client_reports_unsupported_operation(self):
        from unittest.mock import patch
        from ssh_for_agent.executor import Executor
        from ssh_for_agent.enrollment import Target
        from ssh_for_agent.transport import ssh_execute
        from uuid import uuid4

        with tempfile.TemporaryDirectory() as tmp:
            broker = Executor(Path(tmp), ssh_execute)
            broker.enroll(Target("web", "localhost", "ops", 22, [], "", [], ["app.service"]))
            with patch("ssh_for_agent.transport.run_ssh", return_value=((b"", False), (b"", False), 66)):
                reply = broker.handle({"kind": "request", "id": uuid4().hex, "target": "web",
                                       "operation": "recent_logs", "args": {"unit": "app.service"}})
        self.assertEqual(reply["error"]["code"], "unsupported_operation")
