import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest


def operator(state, *args):
    return subprocess.run([sys.executable, "-m", "ssh_for_agent.operator", "--state", str(state), *args],
                          capture_output=True, text=True, timeout=5)


class OperatorCLI(unittest.TestCase):
    def test_same_user_cannot_start_the_agent_listener(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            resp = operator(root, "serve", "--socket", str(root / "sock"),
                            "--agent-user", pwd.getpwuid(os.getuid()).pw_name)
            self.assertNotEqual(resp.returncode, 0)
            self.assertIn("separate_agent_account_required", resp.stderr)
            self.assertFalse((root / "sock").exists())

    def test_direct_enrollment_pins_host_and_protects_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            key = root / "fixture"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            args = ["enroll", "stage", "--destination", "ops@localhost", "--identity", str(key),
                    "--root", "/var/log/app", "--host-key", key.with_suffix(".pub").read_text()]
            enrolled = operator(root, *args)
            self.assertEqual(enrolled.returncode, 0, enrolled.stderr)
            self.assertEqual(json.loads(enrolled.stdout)["host"], "localhost")
            self.assertIn("target_already_enrolled", operator(root, *args).stderr)
