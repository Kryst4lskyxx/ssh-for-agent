import argparse
import asyncio
import json
import os
import pwd
import sqlite3
import subprocess
import sys
from pathlib import Path

from .activation import receive, setup
from .enrollment import ChatAccess, resolve_target
from .executor import Executor
from .protocol import Problem
from .server import serve
from .transport import ssh_execute, verify_target


def decide(executor, rid):
    review = executor.review(rid)
    if review["status"] != "approval_required":
        return executor.handle({"id": rid, "kind": "status"})
    # Read and display through the operator's controlling terminal, never caller-supplied stdin.
    with open("/dev/tty", "w", encoding="utf-8") as screen, open("/dev/tty", encoding="utf-8") as keyboard:
        print(json.dumps(review, indent=2, ensure_ascii=True), file=screen)
        print(f"Type 'approve {rid}' or 'deny {rid}': ", end="", file=screen, flush=True)
        choice = keyboard.readline().rstrip("\n")
    if choice not in {"approve " + rid, "deny " + rid}:
        raise Problem("decision_cancelled")
    return executor.decide(review, choice.startswith("approve "))


def main():
    parser = argparse.ArgumentParser(description="Manage the trusted SSH executor")
    parser.add_argument("--state", type=Path, default=Path.home() / ".ssh-for-agent")
    subs = parser.add_subparsers(dest="action", required=True)
    enroll = subs.add_parser("enroll")
    enroll.add_argument("name")
    dest = enroll.add_mutually_exclusive_group(required=True)
    dest.add_argument("--alias")
    dest.add_argument("--destination")
    enroll.add_argument("--identity")
    enroll.add_argument("--port", type=int)
    enroll.add_argument("--host-key", required=True, help="Independently verified host public key")
    enroll.add_argument("--root", action="append", default=[])
    enroll.add_argument("--service", action="append", default=[])
    listen = subs.add_parser("serve")
    listen.add_argument("--socket", required=True, type=Path)
    listen.add_argument("--agent-user", required=True)
    subs.add_parser("decide").add_argument("request_id")
    enable = subs.add_parser("setup", help="Install on-demand service activation for an agent account")
    enable.add_argument("--agent-user", required=True)
    activate = subs.add_parser("activate", help="Handle one OS-activated connection")
    activate.add_argument("--agent-uid", required=True, type=int)
    for command in (enable, activate):
        command.add_argument("--known-hosts", type=Path, default=Path.home() / ".ssh/known_hosts")
        command.add_argument("--identity-dir", type=Path, default=Path.home() / ".ssh")
        command.add_argument("--root", action="append", default=[])
        command.add_argument("--service", action="append", default=[])
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action in {"setup", "activate"}:
            access = ChatAccess(args.known_hosts.expanduser().resolve(), args.identity_dir.expanduser().resolve(),
                                args.root, args.service)
            if args.action == "setup":
                setup(args, access)
            else:
                receive(args.state, args.agent_uid, access)
            return 0
        executor = Executor(args.state, ssh_execute)
        if args.action == "enroll":
            target = resolve_target(args)
            verify_target(target)
            executor.enroll(target)
            print(json.dumps({"target": target.name, "host": target.host, "user": target.user,
                              "port": target.port, "host_key": target.fingerprint(),
                              "roots": target.roots, "services": target.services}))
        elif args.action == "serve":
            asyncio.run(serve(executor, args.socket, pwd.getpwnam(args.agent_user).pw_uid))
        else:
            print(json.dumps(decide(executor, args.request_id)))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
