import json
import os
import socket
import sys
from uuid import uuid4

from jsonschema.exceptions import ValidationError

from .protocol import (NAME, REQUEST_ID, REQUEST_LIMIT, RESPONSE_LIMIT, VALIDATOR,
                       Problem, encode, read_frame, result, valid)


def invoke(argv):
    req = {"id": uuid4().hex}
    connected = False
    try:
        if len(argv) == 2 and argv[0] == "status" and valid(REQUEST_ID, argv[1]):
            req.update(kind="status", id=argv[1])
        elif len(argv) in (4, 6) and argv[0] == "request":
            if len(argv) == 6:
                if argv[4] != "--id" or not valid(REQUEST_ID, argv[5]):
                    raise Problem("invalid_request_id")
                req["id"] = argv[5]
            if not valid(NAME, argv[1]) or not valid(NAME, argv[2]):
                raise Problem("invalid_request")
            req.update(kind="request", target=argv[1], operation=argv[2], args=json.loads(argv[3]))
        else:
            raise Problem("invalid_usage")
        frame = encode(req)
        if len(frame) > REQUEST_LIMIT:
            raise Problem("request_too_large")
        path = os.environ.get("SSH_FOR_AGENT_SOCKET")
        if not path:
            raise Problem("socket_not_configured")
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
    except (OSError, ValueError, ValidationError, RecursionError) as exc:
        if connected:
            return result(req, "outcome_unknown", "query_status", "executor_reply_lost")
        if isinstance(exc, Problem):
            code = str(exc)
        elif isinstance(exc, OSError):
            code = "executor_unavailable"
        else:
            code = "invalid_request"
        return result(req, "failed", "stop", code)


def main():
    answer = invoke(sys.argv[1:])
    print(json.dumps(answer, separators=(",", ":")))
    return 0 if answer["status"] in {"succeeded", "approval_required"} else 1


if __name__ == "__main__":
    sys.exit(main())
