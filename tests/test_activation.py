import json
import os
import plistlib
import pwd
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4

from ssh_for_agent.activation import definitions
from ssh_for_agent.client import invoke
from ssh_for_agent.endpoint import default_socket
from ssh_for_agent.enrollment import ChatAccess, Target, alias_config, trusted_host_key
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
            link = root / "linked-keys"
            link.symlink_to(keys, target_is_directory=True)
            pending = request("run_command", {"command": "echo hello"}, identity=str(link / "ops"))
            self.assertEqual(pending["status"], "approval_required")
            # The approval process has no chat resolver. It reuses the captured connection and rechecks trust.
            operator = Executor(store, ssh_execute)
            review = operator.review(pending["request_id"])
            self.assertEqual((review["user"], review["host"], review["identities"]), ("ops", "host", [str(key)]))
            hosts.write_text("@revoked host " + pub)
            self.assertEqual(operator.decide(review, True)["error"]["code"], "host_key_revoked")

    def test_existing_enrollments_cannot_expand_or_be_bypassed_by_chat_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            enrolled = Target("web", "old.example", "ops", 22, [], "ssh-rsa old", ["/legacy"], [])
            resolved = replace(enrolled, host="new.example", host_key="ssh-ed25519 new", roots=["/new"])
            access = Mock()
            access.resolve.return_value = resolved
            transport = Mock()
            executor = Executor(Path(tmp), transport, access)
            executor.enroll(enrolled)
            for name, path in [("web", "/legacy/entry"), ("second-alias", "/new/entry")]:
                req = {"kind": "request", "id": uuid4().hex, "operation": "read_file",
                       "target": name, "args": {"path": path}}
                self.assertEqual(executor.handle(req)["error"]["code"], "outside_read_scope")
                access.resolve.assert_called_with(req)
            transport.assert_not_called()

    def test_status_and_duplicate_ids_while_resolving_a_new_alias(self):
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=2) as pool:
            target = Target("web", "host", "ops", 22, [], "ssh-rsa test", [], [])
            access = Mock()
            access.resolve.return_value = target
            executor = Executor(Path(tmp), Mock(), access)
            req = {"kind": "request", "id": uuid4().hex, "target": "web",
                   "operation": "run_command", "args": {"command": "echo ok"}}
            pending = executor.handle(req)
            entered, resume = Event(), Event()

            def resolve(_):
                entered.set()
                if not resume.wait(5):
                    raise RuntimeError("test resolution timed out")
                return target

            access.resolve.side_effect = resolve
            other = {**req, "id": uuid4().hex}
            first = pool.submit(executor.handle, other)
            try:
                self.assertTrue(entered.wait(2))
                status = pool.submit(executor.handle, {"kind": "status", "id": req["id"]})
                self.assertEqual(status.result(timeout=2), pending)
                self.assertEqual(executor.handle(req), pending)
                self.assertEqual(access.resolve.call_count, 2)
            finally:
                resume.set()
            self.assertEqual(first.result()["status"], "approval_required")
            self.assertEqual(executor.handle(other), first.result())

    def test_key_rotation_rechecks_the_reviewed_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hosts = root / "known_hosts"
            keys = []
            for alg in ("ecdsa", "ed25519"):
                key = root / alg
                subprocess.run(["ssh-keygen", "-q", "-t", alg, "-N", "", "-f", str(key)], check=True)
                keys.append(" ".join(key.with_suffix(".pub").read_text().split()[:2]))
            old, new = keys
            hosts.write_text(f"host {old}\n")
            pinned = trusted_host_key("host", 22, hosts)
            hosts.write_text(f"host {old}\nhost {new}\n")
            self.assertEqual(trusted_host_key("host", 22, hosts), new)
            self.assertEqual(trusted_host_key("host", 22, hosts, pinned=pinned), old)
            hosts.write_text(f"host {old}\nhost {new}\n@revoked host {old}\n")
            self.assertEqual(trusted_host_key("host", 22, hosts), new)
            with self.assertRaisesRegex(Problem, "host_key_revoked"):
                trusted_host_key("host", 22, hosts, pinned=old)
            hosts.write_text(f"host {new}\n")
            with self.assertRaisesRegex(Problem, "host_key_changed"):
                trusted_host_key("host", 22, hosts, pinned=old)
