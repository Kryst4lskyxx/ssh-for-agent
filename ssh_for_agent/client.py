import json
import os
import socket
import sqlite3
import sys
from uuid import uuid4

from jsonschema.exceptions import ValidationError

from .endpoint import service_socket
from .protocol import (NAME, REQUEST_ID, REQUEST_LIMIT, RESPONSE_LIMIT, VALIDATOR,
                       Problem, encode, read_frame, result, valid, valid_target)


def invoke(argv):
    req: dict = {"id": uuid4().hex}
    connected = False
    try:
        if len(argv) == 2 and argv[0] == "status" and valid(REQUEST_ID, argv[1]):
            req.update(kind="status", id=argv[1])
        elif len(argv) >= 4 and argv[0] == "request":
            if not valid_target(argv[1]) or not valid(NAME, argv[2]):
                raise Problem("invalid_request")
            req.update(kind="request", target=argv[1], operation=argv[2], args=json.loads(argv[3]))
            options = argv[4:]
            if len(options) % 2 or len(set(options[::2])) != len(options) // 2:
                raise Problem("invalid_usage")
            for flag, value in zip(options[::2], options[1::2]):
                if flag == "--id" and valid(REQUEST_ID, value):
                    req["id"] = value
                elif flag == "--identity" and "@" in argv[1]:
                    req["identity"] = value
                elif flag == "--host" and "@" not in argv[1]:
                    req["host"] = value
                elif flag == "--port" and "@" in argv[1] and value.isascii() and value.isdecimal():
                    req["port"] = int(value)
                else:
                    raise Problem("invalid_request_option")
        else:
            raise Problem("invalid_usage")
        frame = encode(req)
        if len(frame) > REQUEST_LIMIT:
            raise Problem("request_too_large")
        path = os.environ.get("SSH_FOR_AGENT_SOCKET")
        if not path:
            try:
                path = service_socket(os.getuid())
            except Problem as exc:
                if str(exc) != "on_demand_service_not_installed":
                    raise
                from .account_reads import handle
                return handle(req)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(45)
            sock.connect(path)
            connected = True
            sock.sendall(frame)
            with sock.makefile("rb") as reader:
                answer = read_frame(reader, RESPONSE_LIMIT)
            VALIDATOR.validate(answer)
            if answer["request_id"] != req["id"]:
                raise Problem("unexpected_response_id")
            return answer
    except KeyboardInterrupt:
        if connected:
            return result(req, "outcome_unknown", "query_status", "client_interrupted")
        return result(req, "failed", "stop", "client_interrupted")
    except (OSError, sqlite3.Error, ValueError, ValidationError, RecursionError) as exc:
        if connected:
            return result(req, "outcome_unknown", "query_status", "executor_reply_lost")
        if isinstance(exc, Problem):
            code = str(exc)
        elif isinstance(exc, OSError):
            code = "executor_unavailable"
        elif isinstance(exc, sqlite3.Error):
            code = "read_history_unavailable"
        else:
            code = "invalid_request"
        return result(req, "failed", "stop", code)


def main():
    answer = invoke(sys.argv[1:])
    print(json.dumps(answer, separators=(",", ":")))
    return 0 if answer["status"] in {"succeeded", "approval_required"} else 1


if __name__ == "__main__":
    sys.exit(main())
