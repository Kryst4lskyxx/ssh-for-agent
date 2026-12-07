import json
import os
import plistlib
import pwd
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from ssh_for_agent.activation import definitions
from ssh_for_agent.client import invoke
from ssh_for_agent.endpoint import default_socket
from ssh_for_agent.enrollment import ChatAccess, alias_config
from ssh_for_agent.executor import Executor
from ssh_for_agent.protocol import VALIDATOR, Problem
from ssh_for_agent.transport import ssh_execute


class OnDemand(unittest.TestCase):
    def test_on_demand_aliases_reject_match_before_invoking_openssh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "config"
            source.write_text("Host stage\n  HostName example.net\nMatch all\n  User ops\n")
            with self.assertRaisesRegex(Problem, "unsupported_alias_match"):
                alias_config(root, source)

    def test_request_uses_the_same_address_as_both_service_managers(self):
        path = str(default_socket(os.getuid()))
        with patch.dict(os.environ, clear=True), patch("ssh_for_agent.client.service_socket", return_value=path), \
                patch("ssh_for_agent.client.socket.socket") as factory:
            conn = factory.return_value.__enter__.return_value
            conn.makefile.side_effect = KeyboardInterrupt()
            answer = invoke(["request", "ops@host", "disk_usage", "{}", "--identity", "~/.ssh/ops", "--port", "2222"])
            conn.connect.assert_called_once_with(path)
            req = json.loads(conn.sendall.call_args.args[0])
            self.assertEqual((req["target"], req["identity"], req["port"]), ("ops@host", "~/.ssh/ops", 2222))
            self.assertEqual(answer["target"], "ops@host")
        who = pwd.getpwuid(os.getuid()).pw_name
        access = ChatAccess(Path("/trusted/hosts"), Path("/trusted/keys"), ["/srv/log"], [])
        for system in ("linux", "darwin"):
            files = definitions(system, who, os.getuid(), Path("/trusted/state"), access)
            if system == "darwin":
                spec = plistlib.loads(next(iter(files.values())))
                self.assertEqual(spec["Sockets"]["Agent"]["SockPathName"], path)
                self.assertEqual(spec["inetdCompatibility"], {"Wait": False})
                self.assertEqual(spec["UserName"], who)
            else:
                listener = files[f"ssh-for-agent-{os.getuid()}.socket"].decode()
                self.assertIn("ListenStream=" + path, listener)
                self.assertIn("Accept=yes", listener)

    def test_direct_requests_use_only_operator_policy_and_known_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            keys = root / "keys"
            keys.mkdir()
            key = keys / "ops"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            hosts = root / "known_hosts"
            pub = key.with_suffix(".pub").read_text()
            hosts.write_text("host " + pub)
            access = ChatAccess(hosts, keys, ["/srv/log"], [])
            store = root / "state"
            executor = Executor(store, ssh_execute, access)
            def request(op, args, **kw):
                req = {"kind": "request", "id": uuid4().hex, "target": "ops@host",
                       "operation": op, "args": args, "identity": str(key), **kw}
                reply = executor.handle(req)
                VALIDATOR.validate(reply)
                return reply
            self.assertEqual(request("read_file", {"path": "/etc/passwd"})["error"]["code"], "outside_read_scope")
            self.assertEqual(request("disk_usage", {}, identity=str(root / "outside"))["error"]["code"],
                             "identity_outside_allowed_directory")
            self.assertEqual(request("disk_usage", {}, target="ops@unknown")["error"]["code"], "host_key_not_trusted")
            self.assertEqual(request("disk_usage", {}, roots=["/etc"])["error"]["code"], "invalid_request")
            pending = request("run_command", {"command": "echo hello"})
            self.assertEqual(pending["status"], "approval_required")
            # The approval process has no chat resolver. It reuses the captured connection and rechecks trust.
            operator = Executor(store, ssh_execute)
            review = operator.review(pending["request_id"])
            self.assertEqual((review["user"], review["host"], review["identities"]), ("ops", "host", [str(key)]))
            hosts.write_text("@revoked host " + pub)
            self.assertEqual(operator.decide(review, True)["error"]["code"], "host_key_revoked")
