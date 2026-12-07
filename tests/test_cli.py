import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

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
    def test_shell_shortcuts_use_a_literal_login_and_identity(self):
        from ssh_for_agent.account_reads import shell_shortcut
        from ssh_for_agent.protocol import Problem
        with tempfile.TemporaryDirectory() as tmp, patch("pathlib.Path.home", return_value=Path(tmp)), \
                patch.dict(os.environ, SHELL="/bin/zsh"):
            config = Path(tmp) / ".zshrc"
            config.write_text("alias team-ssh='ssh -i ~/.ssh/team -l ops'\n")
            self.assertEqual(shell_shortcut("team-ssh"), ({"-i": "~/.ssh/team", "-l": "ops"}, None))
            config.write_text("alias team-ssh='ssh -i ~/.ssh/team -l ops -v host'\n")
            with self.assertRaisesRegex(Problem, "unsupported_ssh_shortcut"):
                shell_shortcut("team-ssh")

    def test_stopped_installed_service_blocks_the_account_route(self):
        from ssh_for_agent.endpoint import service_socket
        from ssh_for_agent.protocol import Problem
        with tempfile.TemporaryDirectory() as tmp, patch("ssh_for_agent.endpoint.default_socket",
                return_value=Path(tmp) / "absent"), patch("ssh_for_agent.endpoint.os.path.lexists", return_value=True):
            with self.assertRaisesRegex(Problem, "executor_unavailable"):
                service_socket(os.getuid())

    def test_local_read_requires_absence_of_managed_service(self):
        from ssh_for_agent.client import invoke
        from ssh_for_agent.protocol import Problem
        args = ["request", "test", "disk_usage", "{}"]
        with patch.dict(os.environ, clear=True), patch("ssh_for_agent.account_reads.handle") as direct:
            for error in ["unsafe_service_socket", "executor_unavailable"]:
                with patch("ssh_for_agent.client.service_socket", side_effect=Problem(error)):
                    self.assertEqual(invoke(args)["error"]["code"], error)
            with patch.dict(os.environ, SSH_FOR_AGENT_SOCKET="/absent"):
                self.assertEqual(invoke(args)["error"]["code"], "executor_unavailable")
            direct.assert_not_called()

    def test_no_service_cannot_dispatch_a_change(self):
        from ssh_for_agent.client import invoke
        from ssh_for_agent.protocol import Problem
        with patch.dict(os.environ, clear=True), patch("ssh_for_agent.client.service_socket",
                side_effect=Problem("on_demand_service_not_installed")), patch("ssh_for_agent.transport.run_ssh") as ssh:
            rid = uuid4().hex
            for op, args in [("run_command", '{"command":"true"}'), ("restart_service", '{"unit":"test.service"}')]:
                reply = invoke(["request", "test", op, args, "--id", rid])
                self.assertEqual((reply["request_id"], reply["status"], reply["error"]["code"]),
                                 (rid, "failed", "approval_executor_required"))
            ssh.assert_not_called()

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

    def test_interrupt_after_submission_preserves_the_request_id(self):
        from unittest.mock import patch
        from ssh_for_agent.client import invoke

        with patch.dict(os.environ, SSH_FOR_AGENT_SOCKET="/fixture"), patch("socket.socket") as factory:
            connection = factory.return_value.__enter__.return_value
            connection.makefile.side_effect = KeyboardInterrupt()
            answer = invoke(["request", "web", "restart_service", '{"unit":"app.service"}'])
            submitted = json.loads(connection.sendall.call_args.args[0])
        self.assertEqual(answer["next_action"], "query_status")
        self.assertEqual(answer["request_id"], submitted["id"])
        self.assertEqual(answer["error"]["code"], "client_interrupted")
