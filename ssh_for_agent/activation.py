"""Install per-agent socket activation without granting the agent operator access."""
import os
import plistlib
import pwd
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from .endpoint import default_socket
from .enrollment import ChatAccess, UNIT, clean_path
from .executor import Executor
from .protocol import Problem, REQUEST_LIMIT, encode, read_frame, result, valid
from .server import peer_uid
from .transport import ssh_execute


def receive(state, agent_uid, access):
    if agent_uid in {0, os.getuid()} or os.getuid() == 0:
        raise Problem("separate_agent_account_required")
    with socket.fromfd(0, socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        if peer_uid(conn) != agent_uid:
            return
        conn.settimeout(5)
        req = {}
        try:
            with conn.makefile("rb") as reader:
                try:
                    req = read_frame(reader, REQUEST_LIMIT)
                except (ValueError, RecursionError, TimeoutError):
                    raise Problem("invalid_request") from None
            answer = Executor(state, ssh_execute, access).handle(req)
        except Problem as exc:
            answer = result(req, "failed", "stop", str(exc))
        except (OSError, sqlite3.Error):
            answer = result(req, "outcome_unknown", "query_status", "executor_storage_error")
        conn.sendall(encode(answer))


def unit_arg(value):
    # systemd has independent quoting, specifier and environment expansion.
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'


def definitions(platform, operator, agent_uid, state, access):
    label = f"ssh-for-agent-{agent_uid}"
    sock = str(default_socket(agent_uid))
    argv = [sys.executable, "-I", "-m", "ssh_for_agent.operator", "--state", str(state), "activate",
            "--agent-uid", str(agent_uid), "--known-hosts", str(access.known_hosts),
            "--identity-dir", str(access.identity_dir)]
    for path in access.roots:
        argv.extend(["--root", path])
    for unit in access.services:
        argv.extend(["--service", unit])
    if platform == "darwin":
        label = "org.ssh-for-agent." + str(agent_uid)
        spec = {"Label": label, "UserName": operator, "ProgramArguments": argv,
                "EnvironmentVariables": {"HOME": pwd.getpwnam(operator).pw_dir},
                "inetdCompatibility": {"Wait": False},
                "Sockets": {"Agent": {"SockPathName": sock, "SockPathMode": 0o666}}}
        return {label + ".plist": plistlib.dumps(spec)}
    if platform != "linux":
        raise Problem("unsupported_operator_platform")
    listener = f"""[Unit]
Description=SSH requests for agent UID {agent_uid}

[Socket]
ListenStream={sock}
SocketMode=0666
Accept=yes
MaxConnections=8
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
"""
    worker = f"""[Unit]
Description=Handle one agent SSH request

[Service]
User={operator}
ExecStart={' '.join(map(unit_arg, argv))}
StandardInput=socket
StandardOutput=socket
StandardError=journal
NoNewPrivileges=yes
UMask=0077
"""
    return {label + ".socket": listener.encode(), label + "@.service": worker.encode()}


def setup(args, access):
    operator = pwd.getpwuid(os.getuid())
    uid = pwd.getpwnam(args.agent_user).pw_uid
    if uid in {0, operator.pw_uid} or operator.pw_uid == 0:
        raise Problem("separate_agent_account_required")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", operator.pw_name):
        raise Problem("unsupported_operator_name")
    if not all(clean_path(p) for p in access.roots) or not all(valid(UNIT, u) for u in access.services):
        raise Problem("invalid_read_scope")
    state = args.state.expanduser().resolve()
    if any(any(ord(c) < 32 for c in str(p)) for p in (state, access.identity_dir, access.known_hosts, sys.executable)):
        raise Problem("invalid_local_path")
    files = definitions(sys.platform, operator.pw_name, uid, state, access)
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path("/Library/LaunchDaemons" if sys.platform == "darwin" else "/etc/systemd/system")
        for name, contents in files.items():
            path = Path(tmp) / name
            path.write_bytes(contents)
            subprocess.run(["/usr/bin/sudo", "/usr/bin/install", "-o", "root", "-m", "0644",
                            str(path), str(dest / name)], check=True)
        if sys.platform == "darwin":
            plist = dest / next(iter(files))
            job = "system/" + plist.stem
            if subprocess.run(["/bin/launchctl", "print", job], capture_output=True).returncode == 0:
                subprocess.run(["/usr/bin/sudo", "/bin/launchctl", "bootout", job], check=True)
            subprocess.run(["/usr/bin/sudo", "/bin/launchctl", "bootstrap", "system", str(plist)], check=True)
        else:
            subprocess.run(["/usr/bin/sudo", "systemctl", "daemon-reload"], check=True)
            subprocess.run(["/usr/bin/sudo", "systemctl", "enable", "--now", f"ssh-for-agent-{uid}.socket"], check=True)
