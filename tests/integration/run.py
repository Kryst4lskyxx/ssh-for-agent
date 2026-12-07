"""Runs only inside the disposable integration image with its three fixture accounts."""
import json
import os
import pty
import pwd
import select
import subprocess
import sys
import time
from pathlib import Path

base = Path("/home/operator")
sock = Path("/run/ssh-for-agent/socket")
key = base / ".ssh/id_ed25519"
profile = base / ".ssh/config"
state = base / ".ssh-for-agent"
marker = Path("/home/remote/work/approved")
client_cmd = [sys.executable, "-m", "ssh_for_agent.client"]
op_cmd = [sys.executable, "-m", "ssh_for_agent.operator"]


def user_options(user):
    account = pwd.getpwnam(user)
    return dict(user=account.pw_uid, group=account.pw_gid, extra_groups=[],
                env={"HOME": account.pw_dir, "PATH": "/usr/bin:/bin", "SSH_FOR_AGENT_SOCKET": str(sock)})


def run_as(user, *cmd, check=True):
    return subprocess.run(cmd, **user_options(user), capture_output=True, text=True, timeout=15, check=check)


def agent(*args):
    proc = run_as("agent", *client_cmd, *args, check=False)
    return json.loads(proc.stdout)


def terminal_approve(rid):
    # Give the operator CLI its own controlling tty and read the exact review before answering.
    child, master = pty.fork()
    if child == 0:
        opts = user_options("operator")
        os.setgroups([])
        os.setgid(opts["group"])
        os.setuid(opts["user"])
        os.execve(sys.executable, [*op_cmd, "decide", rid], opts["env"])
    transcript = b""
    try:
        while b"Type 'approve " not in transcript:
            assert select.select([master], [], [], 5)[0], transcript
            transcript += os.read(master, 8192)
        assert b'"host": "127.0.0.1"' in transcript and b'"command":' in transcript
        os.write(master, ("approve " + rid + "\n").encode())
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            pid, status = os.waitpid(child, os.WNOHANG)
            if pid:
                assert os.waitstatus_to_exitcode(status) == 0
                return
            time.sleep(0.05)
        raise TimeoutError("operator failed to finish")
    finally:
        os.close(master)


def main():
    run_as("operator", "mkdir", "-m", "700", str(key.parent))
    run_as("operator", "ssh-keygen", "-q", "-N", "", "-t", "ed25519", "-f", str(key))
    run_as("operator", "touch", str(profile))
    profile.write_text("Host stage\n HostName 127.0.0.1\n User remote\n Port 2222\n IdentityFile ~/.ssh/id_ed25519\n")
    host = Path("/tmp/fixture-host")
    subprocess.run(["ssh-keygen", "-q", "-N", "", "-t", "ed25519", "-f", str(host)], check=True)
    run_as("remote", "mkdir", "-m", "700", "/home/remote/.ssh", "/home/remote/work")
    auth = Path("/home/remote/.ssh/authorized_keys")
    auth.write_bytes(key.with_suffix(".pub").read_bytes())
    os.chown(auth, pwd.getpwnam("remote").pw_uid, pwd.getpwnam("remote").pw_gid)
    run_as("remote", "sh", "-c", "echo hello > /home/remote/work/log")
    config = Path("/tmp/fixture-sshd.conf")
    config.write_text(f"ListenAddress 127.0.0.1\nPort 2222\nHostKey {host}\nPasswordAuthentication no\nAllowUsers remote\n")
    sshd = subprocess.Popen(["/usr/sbin/sshd", "-D", "-e", "-f", str(config)])
    sock.parent.mkdir(mode=0o755)
    os.chown(sock.parent, pwd.getpwnam("operator").pw_uid, pwd.getpwnam("operator").pw_gid)
    try:
        for name, source in [("alias", ["--alias", "stage"]),
                             ("direct", ["--destination", "remote@127.0.0.1", "--port", "2222", "--identity", str(key)])]:
            receipt = run_as("operator", *op_cmd, "enroll", name, *source, "--root", "/home/remote/work",
                             "--service", "example.service", "--host-key", host.with_suffix(".pub").read_text())
            assert json.loads(receipt.stdout)["roots"] == ["/home/remote/work"]
        rejected = run_as("operator", *op_cmd, "enroll", "wrong-pin", "--alias", "stage",
                          "--host-key", key.with_suffix(".pub").read_text(), check=False)
        assert rejected.returncode and "enrollment_verification_failed" in rejected.stderr
        broker = subprocess.Popen([*op_cmd, "serve", "--socket", str(sock), "--agent-user", "agent"],
                                  **user_options("operator"))
        try:
            for _ in range(100):
                if sock.exists():
                    break
                time.sleep(0.05)
            assert run_as("agent", "test", "-r", str(key), check=False).returncode != 0
            assert run_as("agent", "test", "-r", str(state / "executor.sqlite"), check=False).returncode != 0
            for target in ["alias", "direct"]:
                answer = agent("request", target, "read_file", '{"path":"/home/remote/work/log"}')
                assert answer.get("data") == {"text": "hello\n", "truncated": False}, answer
            disk = agent("request", "direct", "disk_usage", "{}")
            assert disk["data"]["total_bytes"] >= disk["data"]["available_bytes"] > 0, disk
            refused = agent("request", "wrong-pin", "disk_usage", "{}")
            assert refused["error"]["code"] == "unknown_target", refused
            blocked = agent("request", "alias", "read_file", '{"path":"/etc/passwd"}')
            assert blocked["error"]["code"] == "outside_read_scope", blocked
            unsupported = agent("request", "alias", "service_status", '{"unit":"example.service"}')
            assert unsupported["error"]["code"] == "unsupported_operation", unsupported
            change = agent("request", "alias", "run_command", json.dumps({"command": f"echo done >> {marker}"}))
            assert change["status"] == "approval_required" and not marker.exists(), change
            rid = change["request_id"]
            fake = run_as("agent", *op_cmd, "--state", str(state), "decide", rid, check=False)
            assert fake.returncode != 0 and not marker.exists()
            terminal_approve(rid)
            assert agent("status", rid)["status"] == "succeeded"
            run_as("operator", *op_cmd, "decide", rid)
            assert marker.read_text() == "done\n"
            failed = agent("request", "direct", "run_command",
                           json.dumps({"command": "echo incomplete >&2; exit 7"}))
            terminal_approve(failed["request_id"])
            diagnostic = agent("status", failed["request_id"])
            assert diagnostic["error"]["diagnostics"]["stderr"] == "incomplete\n", diagnostic
            assert diagnostic["next_action"] == "inspect_before_retry"
            print("Passed alias/direct SSH, host pinning, scoped reads, unavailable systemd, OS isolation, approval, replay and nonzero exit.")
        finally:
            broker.terminate()
            broker.wait(5)
    finally:
        sshd.terminate()
        sshd.wait(5)


if __name__ == "__main__":
    main()
