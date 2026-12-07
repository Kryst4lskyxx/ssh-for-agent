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
from tempfile import TemporaryDirectory

from ssh_for_agent.activation import definitions
from ssh_for_agent.endpoint import default_socket
from ssh_for_agent.enrollment import ChatAccess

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


def check_on_demand(host):
    uid = pwd.getpwnam("agent").pw_uid
    op = pwd.getpwnam("operator")
    address = default_socket(uid)
    known = key.parent / "known_hosts"
    known.write_text("[127.0.0.1]:2222 " + host.with_suffix(".pub").read_text())
    os.chown(known, op.pw_uid, op.pw_gid)
    access = ChatAccess(known, key.parent, ["/home/remote/work"], [])
    with TemporaryDirectory() as tmp:
        units = []
        for name, data in definitions("linux", "operator", uid, state, access).items():
            unit = Path(tmp) / name
            unit.write_bytes(data)
            units.append(str(unit))
        subprocess.run(["systemd-analyze", "verify", *units], check=True)

    # Exercise systemd's real per-connection inetd handoff without running PID 1 in the test image.
    manager = subprocess.Popen(["systemd-socket-activate", "--inetd", "--accept", "--listen", str(address),
                                "setpriv", "--reuid", str(op.pw_uid), "--regid", str(op.pw_gid), "--clear-groups",
                                "/usr/bin/env", "HOME=" + str(base), sys.executable, "-I", "-m",
                                "ssh_for_agent.operator", "--state", str(state), "activate", "--agent-uid", str(uid),
                                "--known-hosts", str(known), "--identity-dir", str(key.parent),
                                "--root", "/home/remote/work"])
    def invoke(*args):
        opts = user_options("agent")
        del opts["env"]["SSH_FOR_AGENT_SOCKET"]
        p = subprocess.run([*client_cmd, *args], **opts, capture_output=True, text=True, timeout=15)
        return json.loads(p.stdout)

    try:
        for _ in range(100):
            if address.exists():
                break
            time.sleep(0.05)
        address.chmod(0o666)
        assert not state.exists()
        for target, extra in [("stage", []), ("remote@127.0.0.1", ["--identity", "~/.ssh/id_ed25519", "--port", "2222"])]:
            read = invoke("request", target, "read_file", '{"path":"/home/remote/work/log"}', *extra)
            assert read.get("data", {}).get("text") == "hello\n", read
            excerpt = invoke("request", target, "read_file", '{"path":"/home/remote/work/log","max_bytes":2}', *extra)
            assert excerpt.get("data") == {"text": "he", "truncated": True}, excerpt
        restricted = invoke("request", "stage", "read_file", '{"path":"/etc/shadow"}')
        assert restricted["error"]["code"] == "outside_read_scope", restricted
        out = marker.with_name("on-demand")
        change = invoke("request", "stage", "run_command", json.dumps({"command": f"echo approved >> {out}"}))
        assert change["status"] == "approval_required" and not out.exists(), change
        rid = change["request_id"]
        assert invoke("status", rid)["status"] == "approval_required"
        terminal_approve(rid)
        assert invoke("status", rid)["status"] == "succeeded"
        run_as("operator", *op_cmd, "decide", rid)
        assert out.read_text() == "approved\n"
        print("Passed on-demand alias and direct SSH, scoped reads, independent change approval and replay.")
    finally:
        manager.terminate()
        manager.wait(5)


def check_first_use():
    opts = user_options("operator")
    del opts["env"]["SSH_FOR_AGENT_SOCKET"]

    def invoke(*args):
        process = subprocess.run([*client_cmd, *args], **opts, capture_output=True, text=True, timeout=15)
        return json.loads(process.stdout)

    source = "/srv/scheduler/jobs/example.py"
    Path(source).parent.mkdir(parents=True, exist_ok=True)
    physical = Path("/home/remote/work/fixture.py")
    physical.write_text("# fixture file\n")
    Path(source).symlink_to(physical)
    shortcut = base / ".zshrc"
    shortcut.write_text("alias team-ssh='ssh -i ~/.ssh/id_ed25519 -p 2222 -l remote'\n")
    os.chown(shortcut, opts["user"], opts["group"])
    standard = key.parent / "known_hosts"
    pinned = key.parent / "team_hosts"
    standard.rename(pinned)
    opts["env"]["SSH_FOR_AGENT_READ_KNOWN_HOSTS"] = str(pinned)
    assert invoke("request", "team-ssh", "disk_usage", "{}")["error"]["code"] == "ssh_shortcut_needs_host"
    for target, extra in [("stage", []), ("team-ssh", ["--host", "127.0.0.1"]),
                          ("remote@127.0.0.1", ["--identity", str(key), "--port", "2222"])]:
        read = invoke("request", target, "read_file", json.dumps({"path": source, "max_bytes": 12000}), *extra)
        assert read.get("data") == {"text": "# fixture file\n", "truncated": False}, read
        assert invoke("status", read["request_id"]) == read
    del opts["env"]["SSH_FOR_AGENT_READ_KNOWN_HOSTS"]
    repeat = invoke("request", "team-ssh", "disk_usage", "{}", "--host", "127.0.0.1")
    assert repeat["status"] == "succeeded", repeat
    previous = pinned.read_text()
    pinned.write_text("@revoked " + previous)
    revoked = invoke("request", "team-ssh", "disk_usage", "{}", "--host", "127.0.0.1")
    assert revoked["error"]["code"] == "host_key_revoked", revoked
    pinned.write_text(previous)
    pinned.rename(standard)
    for operation, args in [("run_command", {"command": "echo test"}), ("restart_service", {"unit": "app.service"})]:
        reply = invoke("request", "stage", operation, json.dumps(args))
        assert reply["error"]["code"] == "approval_executor_required", reply
    print("Passed first-use file inspection by alias and key, read receipts, and refusal of writes without an executor.")


def main():
    run_as("operator", "mkdir", "-m", "700", str(key.parent))
    run_as("operator", "ssh-keygen", "-q", "-N", "", "-t", "ed25519", "-f", str(key))
    run_as("operator", "touch", str(profile))
    profile.write_text("Include hosts.conf\n")
    included = key.parent / "hosts.conf"
    included.write_text("Host stage\n HostName 127.0.0.1\n User remote\n Port 2222\n IdentityFile ~/.ssh/id_ed25519\n")
    os.chown(included, pwd.getpwnam("operator").pw_uid, pwd.getpwnam("operator").pw_gid)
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
        check_on_demand(host)
        check_first_use()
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
