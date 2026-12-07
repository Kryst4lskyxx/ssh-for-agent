import json
import re
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator

VALIDATOR = Draft202012Validator(json.loads(Path(__file__).with_name("result.schema.json").read_text()))
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
DESTINATION = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}@(?:[A-Za-z0-9][A-Za-z0-9.:-]{0,252}|\[[0-9A-Fa-f:]+\])")
REQUEST_ID = re.compile(r"[0-9a-f]{32}")
READS = {"read_file", "disk_usage", "service_status", "recent_logs"}
REQUEST_LIMIT = 32 * 1024
RESPONSE_LIMIT = 512 * 1024


class Problem(ValueError):
    """A stable, locally assigned error code."""


class CommandFailed(Problem):
    def __init__(self, diagnostics):
        super().__init__("remote_command_failed")
        self.diagnostics = diagnostics


def valid(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def valid_target(value):
    return valid(NAME, value) or valid(DESTINATION, value)


def result(req, status, action, code=None, *, diagnostics=None, **fields):
    rid = req.get("id")
    obj = dict(schema_version=1, request_id=rid if valid(REQUEST_ID, rid) else uuid4().hex,
               target=req.get("target") if valid_target(req.get("target")) else None,
               operation=req.get("operation") if valid(NAME, req.get("operation")) else None,
               status=status, next_action=action, **fields)
    if code:
        obj["error"] = {"code": code}
        if diagnostics is not None:
            obj["error"]["diagnostics"] = diagnostics
    VALIDATOR.validate(obj)
    return obj


def encode(obj):
    return (json.dumps(obj, separators=(",", ":"), allow_nan=False) + "\n").encode()


def read_frame(stream, limit):
    line = stream.readline(limit + 1)
    if len(line) > limit or not line.endswith(b"\n"):
        raise Problem("invalid_frame")
    obj = json.loads(line)
    if not isinstance(obj, dict):
        raise Problem("invalid_frame")
    return obj
