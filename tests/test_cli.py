import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


def client(*args, socket_path):
    proc = subprocess.run(
        [sys.executable, "-m", "ssh_for_agent.client", *args],
        env={**os.environ, "SSH_FOR_AGENT_SOCKET": str(socket_path)},
        cwd=ROOT, capture_output=True, text=True, timeout=10,
    )
    result = json.loads(proc.stdout)
    schema = json.loads((ROOT / "ssh_for_agent/result.schema.json").read_text())
    Draft202012Validator(schema).validate(result)
    return result


class AgentCLI(unittest.TestCase):
    def test_lost_executor_returns_an_addressable_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = client("request", "web", "disk_usage", "{}", socket_path=Path(tmp) / "absent")
        self.assertEqual(result["error"]["code"], "executor_unavailable")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["target"], "web")
        self.assertEqual(result["operation"], "disk_usage")
        self.assertTrue(result["request_id"])

    def test_malformed_input_uses_the_same_schema(self):
        for args in [[], ["status", "no"], ["request", "web", "disk_usage", "{"],
                     ["request", "web", "disk_usage", "{}", "--id", "bad"]]:
            result = client(*args, socket_path="/absent")
            self.assertEqual(result["status"], "failed")
