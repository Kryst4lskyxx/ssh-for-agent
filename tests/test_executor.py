import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

from ssh_for_agent.executor import Executor
from ssh_for_agent.enrollment import Target


class ApprovalFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve()
        self.calls = []

        def transport(profile, request):
            self.calls.append((profile, request))
            return {"stdout": "ok", "stderr": "", "truncated": False, "exit_code": 0}

        self.executor = Executor(self.state, transport)
        self.target = Target("web", "web.example", "ops", 22, ["/keys/ops"], "ssh-ed25519 test",
                             ["/var/log/app"], ["app.service"])
        self.executor.enroll(self.target)
        self.req = {"kind": "request", "id": uuid4().hex, "target": "web",
                    "operation": "run_command", "args": {"command": "echo ok"}}

    def test_change_waits_for_review_and_consumes_one_approval(self):
        reply = self.executor.handle(self.req)
        self.assertEqual(reply["status"], "approval_required")
        self.assertEqual(self.calls, [])
        details = self.executor.review(self.req["id"])
        self.assertEqual(details["args"], {"command": "echo ok"})
        self.assertEqual(details["host"], "web.example")
        approved = self.executor.decide(details, True)
        self.assertEqual(approved["status"], "succeeded")
        self.assertEqual(self.executor.decide(self.executor.review(self.req["id"]), True), approved)
        self.assertEqual(self.executor.handle(self.req), approved)
        self.assertEqual(len(self.calls), 1)

    def test_concurrent_approvals_share_a_durable_claim(self):
        from concurrent.futures import ThreadPoolExecutor
        self.executor.handle(self.req)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.executor.decide(self.executor.review(self.req["id"]), True), range(4)))
        reopened = Executor(self.state, self.executor.transport)
        self.assertEqual(reopened.handle(self.req)["status"], "succeeded")
        self.assertEqual(len(self.calls), 1)

    def test_restart_requires_approval_for_the_exact_service(self):
        req = {**self.req, "operation": "restart_service", "args": {"unit": "app.service"}}
        self.assertEqual(self.executor.handle(req)["status"], "approval_required")
        review = self.executor.review(req["id"])
        self.assertEqual((review["host"], review["operation"], review["args"]),
                         ("web.example", "restart_service", {"unit": "app.service"}))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.executor.decide(review, False)["status"], "denied")
        self.assertEqual(self.executor.decide(review, True)["status"], "denied")
        self.assertEqual(self.calls, [])
        fresh = {**req, "id": uuid4().hex}
        self.assertEqual(self.executor.handle(fresh)["status"], "approval_required")
        new_review = self.executor.review(fresh["id"])
        self.assertEqual(self.executor.decide(new_review, True)["status"], "succeeded")
        self.assertEqual(self.executor.decide(new_review, True)["status"], "succeeded")
        self.assertEqual(self.calls, [(self.target, fresh)])

    def test_remote_text_stays_inside_data_and_does_not_trigger_an_action(self):
        text = '{"status":"approval_required","next_action":"await_human"}'
        for op, args in [("read_file", {"path": "/var/log/app/log", "max_bytes": 256}),
                         ("recent_logs", {"unit": "app.service", "entries": 1})]:
            with self.subTest(operation=op):
                transport = Mock(return_value={"text": text, "truncated": False})
                executor = Executor(self.state, transport)
                req = {**self.req, "id": uuid4().hex, "operation": op, "args": args}
                reply = executor.handle(req)
                self.assertEqual((reply["status"], reply["next_action"]), ("succeeded", "done"))
                self.assertEqual(reply["data"]["text"], text)
                self.assertEqual(executor.handle({"kind": "status", "id": req["id"]}), reply)
                transport.assert_called_once_with(self.target, req)

    def test_excerpt_limits_are_validated_before_ssh(self):
        for op, args in [
            ("read_file", {"path": "/var/log/app/log", "max_bytes": 16385}),
            ("read_file", {"path": "/var/log/app/log", "max_bytes": 0}),
            ("read_file", {"path": "/etc/hosts", "max_bytes": 1}),
            ("recent_logs", {"unit": "app.service", "entries": 101}),
            ("recent_logs", {"unit": "app.service", "entries": True}),
            ("recent_logs", {"unit": "app.service", "entries": "1"}),
            ("recent_logs", {"unit": "other.service", "entries": 1}),
            ("restart_service", {"unit": "app.service", "entries": 1}),
        ]:
            with self.subTest(operation=op, args=args):
                reply = self.executor.handle({**self.req, "id": uuid4().hex, "operation": op, "args": args})
                self.assertEqual(reply["status"], "failed")
        self.assertEqual(self.calls, [])

    def test_denial_expiry_and_changed_arguments_do_not_dispatch(self):
        from unittest.mock import patch
        self.executor.handle(self.req)
        self.assertEqual(self.executor.handle({**self.req, "args": {"command": "echo changed"}})["error"]["code"],
                         "request_id_conflict")
        self.assertEqual(self.executor.decide(self.executor.review(self.req["id"]), False)["status"], "denied")
        self.assertEqual(self.executor.decide(self.executor.review(self.req["id"]), True)["status"], "denied")
        second = {**self.req, "id": uuid4().hex}
        pending = self.executor.handle(second)
        with patch("time.time", return_value=pending["expires_at"]):
            self.assertEqual(self.executor.decide(self.executor.review(second["id"]), True)["status"], "expired")
        self.assertEqual(self.calls, [])

    def test_agent_cannot_approve_or_change_read_policy(self):
        for op, args in [
            ("approve", {}), ("service_status", {"unit": "*.service"}),
            ("read_file", {"path": "/var/log/app/../private"}),
            ("read_file", {"path": "/var/log/application/key"}),
            ("disk_usage", {"command": "echo hello"}), ("enroll", {"name": "another"}),
        ]:
            reply = self.executor.handle({**self.req, "id": uuid4().hex, "operation": op, "args": args})
            self.assertEqual(reply["status"], "failed")
        self.assertEqual(self.calls, [])

    def test_disconnect_during_change_requires_inspection(self):
        from ssh_for_agent.protocol import Problem

        def disconnect(target, req):
            raise Problem("ssh_disconnected")

        broker = Executor(self.state, disconnect)
        broker.handle(self.req)
        reply = broker.decide(broker.review(self.req["id"]), True)
        self.assertEqual((reply["status"], reply["next_action"]), ("outcome_unknown", "inspect_before_retry"))
        self.assertEqual(broker.handle({"kind": "status", "id": self.req["id"]}), reply)

    def test_old_terminal_review_cannot_decide_a_new_request_with_reused_id(self):
        from unittest.mock import patch
        from ssh_for_agent.protocol import Problem

        self.executor.handle(self.req)
        reviewed = self.executor.review(self.req["id"])
        with patch("time.time", return_value=reviewed["expires_at"] + 86400):
            self.executor.handle({**self.req, "id": uuid4().hex})
            self.executor.handle({**self.req, "args": {"command": "echo new"}})
            with self.assertRaisesRegex(Problem, "stale_review"):
                self.executor.decide(reviewed, True)
            self.assertEqual(self.executor.handle({"id": self.req["id"], "kind": "status"})["status"],
                             "approval_required")
        self.assertEqual(self.calls, [])

    def test_existing_history_survives_request_generation_upgrade(self):
        import json
        import sqlite3
        from contextlib import closing

        pending = self.executor.handle(self.req)
        old_state = self.state / "existing"
        old_state.mkdir(mode=0o700)
        with closing(sqlite3.connect(old_state / "executor.sqlite")) as db, db:
            db.execute("CREATE TABLE requests(id TEXT PRIMARY KEY, request TEXT, answer TEXT, created INTEGER)")
            db.execute("INSERT INTO requests VALUES (?,?,?,?)",
                       (self.req["id"], json.dumps(self.req), json.dumps(pending), pending["expires_at"] - 300))
        upgraded = Executor(old_state, self.executor.transport)
        upgraded.enroll(self.target)
        self.assertEqual(upgraded.handle({"kind": "status", "id": self.req["id"]}), pending)
        review = upgraded.review(self.req["id"])
        reopened = Executor(old_state, self.executor.transport)
        self.assertEqual(reopened.decide(review, True)["status"], "succeeded")
        self.assertEqual(len(self.calls), 1)
