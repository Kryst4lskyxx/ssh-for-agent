import json
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from uuid import uuid4

from jsonschema.exceptions import ValidationError

from .enrollment import UNIT, Target, clean_path, private_dir
from .protocol import NAME, READS, REQUEST_ID, CommandFailed, Problem, result, valid, valid_target

APPROVAL_SECONDS = 300
HISTORY_SECONDS = 24 * 60 * 60
MAX_REQUESTS = 4096


@dataclass
class StoredRequest:
    request: dict
    answer: dict
    generation: str
    profile: Target | None


def check_args(target, operation, args):
    if not isinstance(args, dict):
        raise Problem("invalid_arguments")
    fields = {"read_file": {"path"}, "disk_usage": set(), "recent_logs": {"unit"},
              "service_status": {"unit"}, "restart_service": {"unit"}, "run_command": {"command"}}
    optional = {"read_file": {"max_bytes"}, "recent_logs": {"entries"}}
    required = fields.get(operation)
    if required is None or not required <= args.keys() <= required | optional.get(operation, set()):
        raise Problem("invalid_operation_or_arguments")
    for field, maximum in (("max_bytes", 16384), ("entries", 100)):
        if field in args and (type(args[field]) is not int or not 1 <= args[field] <= maximum):
            raise Problem("invalid_arguments")
    if operation == "read_file":
        path = args["path"]
        if not clean_path(path) or (target is not None and not any(path.startswith(root + "/") for root in target.roots)):
            raise Problem("outside_read_scope")
    elif "unit" in args:
        if not valid(UNIT, args["unit"]) or (target is not None and args["unit"] not in target.services):
            raise Problem("outside_service_scope")
    elif operation == "run_command":
        command = args["command"]
        if not isinstance(command, str) or not command.strip() or "\x00" in command or len(command) > 8192:
            raise Problem("invalid_command")


class Executor:
    def __init__(self, state, transport, chat_access=None, *, account_reads_only=False):
        self.state = private_dir(state)
        self.transport = transport
        self.chat_access = chat_access
        self.account_reads_only = account_reads_only
        with self.database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS targets(name TEXT PRIMARY KEY, profile TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS requests(
                id TEXT PRIMARY KEY, request TEXT NOT NULL, answer TEXT NOT NULL,
                created INTEGER NOT NULL, generation TEXT NOT NULL, profile TEXT)""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(requests)")}
            if "generation" not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN generation TEXT NOT NULL DEFAULT ''")
                db.execute("UPDATE requests SET generation=lower(hex(randomblob(16)))")
            if "profile" not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN profile TEXT")

    @contextmanager
    def database(self):
        with closing(sqlite3.connect(self.state / "executor.sqlite", timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def enroll(self, target):
        with self.database() as db:
            try:
                db.execute("INSERT INTO targets VALUES (?,?)", (target.name, json.dumps(asdict(target))))
            except sqlite3.IntegrityError:
                raise Problem("target_already_enrolled") from None

    @staticmethod
    def target(db, name):
        row = db.execute("SELECT profile FROM targets WHERE name=?", (name,)).fetchone()
        if not row:
            raise Problem("unknown_target")
        return Target(**json.loads(row[0]))

    @staticmethod
    def save(db, answer, generation):
        db.execute("UPDATE requests SET answer=? WHERE id=? AND generation=?",
                   (json.dumps(answer), answer["request_id"], generation))

    def lookup(self, db, rid):
        row = db.execute("SELECT request,answer,generation,profile FROM requests WHERE id=?", (rid,)).fetchone()
        if not row:
            raise Problem("unknown_request")
        req, answer = json.loads(row["request"]), json.loads(row["answer"])
        if answer["status"] == "approval_required" and time.time() >= answer["expires_at"]:
            answer = result(req, "expired", "stop", "approval_expired")
            self.save(db, answer, row["generation"])
        profile = Target(**json.loads(row["profile"])) if row["profile"] else None
        return StoredRequest(req, answer, row["generation"], profile)

    def replay(self, db, req):
        if db.execute("SELECT 1 FROM requests WHERE id=?", (req["id"],)).fetchone():
            stored = self.lookup(db, req["id"])
            if stored.request != req:
                raise Problem("request_id_conflict")
            return stored.answer
        return None

    def handle(self, req):
        try:
            if not valid(REQUEST_ID, req.get("id")):
                raise Problem("invalid_request_id")
            if req.get("kind") == "status" and set(req) == {"id", "kind"}:
                with self.database() as db:
                    return self.lookup(db, req["id"]).answer
            required = {"kind", "id", "operation", "target", "args"}
            options = {"identity", "port", "host"} if self.account_reads_only else {"identity", "port"}
            if (not required <= req.keys() <= required | options or req["kind"] != "request"
                    or not valid_target(req["target"]) or not valid(NAME, req["operation"])):
                raise Problem("invalid_request")
            if self.account_reads_only:
                if req["operation"] not in READS:
                    raise Problem("approval_executor_required")
                # The caller's SSH account supplies the file and service permissions.
                check_args(None, req["operation"], req["args"])
            target = None
            if self.chat_access is not None:
                with self.database() as db:
                    cached = self.replay(db, req)
                    if cached is not None:
                        return cached
                try:
                    target = self.chat_access.resolve(req)
                except Problem:
                    raise
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    raise Problem("target_resolution_failed") from None
            with self.database() as db:
                cached = self.replay(db, req)
                if cached is not None:
                    return cached
                profile = None
                if target is not None:
                    profile = json.dumps(asdict(target))
                    # DNS aliases and key rotation make host equivalence ambiguous in a shared state.
                    for row in db.execute("SELECT profile FROM targets"):
                        enrolled = Target(**json.loads(row[0]))
                        if target.user == enrolled.user:
                            check_args(enrolled, req["operation"], req["args"])
                else:
                    if "identity" in req or "port" in req:
                        raise Problem("enrolled_target_override")
                    target = self.target(db, req["target"])
                if not self.account_reads_only:
                    check_args(target, req["operation"], req["args"])
                now = int(time.time())
                db.execute("DELETE FROM requests WHERE created < ?", (now - HISTORY_SECONDS,))
                if db.execute("SELECT count(*) FROM requests").fetchone()[0] >= MAX_REQUESTS:
                    raise Problem("request_history_full")
                if req["operation"] in READS:
                    answer = result(req, "outcome_unknown", "retry_read", "execution_started")
                else:
                    answer = result(req, "approval_required", "await_human",
                                    expires_at=now + APPROVAL_SECONDS)
                generation = uuid4().hex
                db.execute("INSERT INTO requests(id,request,answer,created,generation,profile) VALUES (?,?,?,?,?,?)",
                           (req["id"], json.dumps(req), json.dumps(answer), now, generation, profile))
            if answer["status"] == "approval_required":
                return answer
            return self.execute(target, req, generation)
        except Problem as exc:
            return result(req, "failed", "stop", str(exc))

    def review(self, rid):
        with self.database() as db:
            stored = self.lookup(db, rid)
            req, answer = stored.request, stored.answer
            profile = stored.profile or self.target(db, req["target"])
        return {"request_id": rid, "generation": stored.generation,
                "target": profile.name, "host": profile.host, "user": profile.user,
                "port": profile.port, "host_key": profile.fingerprint(), "identities": profile.identities,
                "operation": req["operation"],
                "args": req["args"], "status": answer["status"], "expires_at": answer.get("expires_at")}

    def decide(self, review, approve):
        with self.database() as db:
            stored = self.lookup(db, review["request_id"])
            if stored.generation != review["generation"]:
                raise Problem("stale_review")
            req, answer = stored.request, stored.answer
            if answer["status"] != "approval_required":
                return answer
            if not approve:
                answer = result(req, "denied", "stop", "human_denied")
                self.save(db, answer, stored.generation)
                return answer
            target = stored.profile or self.target(db, req["target"])
            # Commit the claim before dispatch. A crash can never make this approval reusable.
            self.save(db, result(req, "outcome_unknown", "inspect_before_retry", "execution_started"),
                      stored.generation)
        return self.execute(target, req, stored.generation)

    def execute(self, target, req, generation):
        change = req["operation"] not in READS
        try:
            data = self.transport(target, req)
            answer = result(req, "succeeded", "done", data=data)
        except CommandFailed as exc:
            answer = result(req, "failed", "inspect_before_retry", str(exc), diagnostics=exc.diagnostics)
        except Problem as exc:
            code = str(exc)
            uncertain = change and code in {"ssh_disconnected", "execution_timeout", "invalid_remote_reply"}
            if change:
                action = "inspect_before_retry"
            elif code in {"ssh_disconnected", "execution_timeout"}:
                action = "retry_read"
            else:
                action = "stop"
            answer = result(req, "outcome_unknown" if uncertain else "failed", action, code)
        except (OSError, ValueError, ValidationError, RecursionError):
            answer = result(req, "outcome_unknown" if change else "failed",
                            "inspect_before_retry" if change else "stop", "invalid_remote_reply")
        with self.database() as db:
            self.save(db, answer, generation)
        return answer
