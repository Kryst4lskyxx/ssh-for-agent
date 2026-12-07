import asyncio
import json
import shlex
import tempfile
from pathlib import Path

from .enrollment import trusted_host_key
from .protocol import READS, CommandFailed, Problem, encode

TEXT_LIMIT = 16384
REMOTE_SOURCE = Path(__file__).with_name("remote.py").read_text()
READ_COMMAND = "exec /usr/bin/python3 -IS -c " + shlex.quote(REMOTE_SOURCE)


async def run_bounded(argv, payload, limit):
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE,
                                               stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    assert proc.stdin and proc.stdout and proc.stderr
    writer = proc.stdin

    async def feed():
        try:
            writer.write(payload)
            await writer.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            writer.close()

    async def consume(stream):
        buf = bytearray()
        truncated = False
        while chunk := await stream.read(16384):
            room = limit - len(buf)
            buf.extend(chunk[:room])
            truncated |= len(chunk) > room
        return bytes(buf), truncated

    try:
        _, stdout, stderr, code = await asyncio.wait_for(asyncio.gather(
            feed(), consume(proc.stdout), consume(proc.stderr), proc.wait()), 30)
        return stdout, stderr, code
    except asyncio.TimeoutError:
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()
        raise Problem("execution_timeout") from None


def run_ssh(profile, remote, payload, limit):
    if profile.trust_file:
        trusted_host_key(profile.host, profile.port, Path(profile.trust_file), pinned=profile.host_key)
    # mkstemp creates an owner-only file. Its unambiguous path is independent of alias/config expansion.
    with tempfile.NamedTemporaryFile(dir="/tmp", prefix="safe-ssh-host-") as known:
        known.write(("enrolled " + profile.host_key + "\n").encode())
        known.flush()
        argv = ["/usr/bin/ssh", "-F", "/dev/null", "-T", "-a", "-x",
                "-o", "BatchMode=yes", "-o", "IdentitiesOnly=" + ("yes" if profile.identities else "no"),
                "-o", "IdentityFile=none",
                "-o", "StrictHostKeyChecking=yes",
                "-o", "HostKeyAlias=enrolled", "-o", "UserKnownHostsFile=" + known.name,
                "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UpdateHostKeys=no", "-o", "CheckHostIP=no",
                "-o", "ClearAllForwardings=yes", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                "-o", "PreferredAuthentications=publickey", "-o", "ConnectTimeout=8", "-o", "EscapeChar=none"]
        for identity in profile.identities:
            argv.extend(["-i", identity])
        argv.extend(["-p", str(profile.port), "-l", profile.user, "--", profile.host, remote])
        return asyncio.run(run_bounded(argv, payload, limit))


def verify_target(profile):
    _, _, code = run_ssh(profile, ":", b"", 1024)
    if code:
        raise Problem("enrollment_verification_failed")


def ssh_read(profile, request, *, resolve_file_path=False):
    op = request["operation"]
    if op not in READS:
        raise Problem("invalid_read_operation")
    payload = {"operation": op, "args": request["args"]}
    if resolve_file_path and op == "read_file":
        payload["resolve_file_path"] = True
    out, _, code = run_ssh(profile, READ_COMMAND, encode(payload), 128 * 1024)
    if code == 255 or code < 0:
        raise Problem("ssh_disconnected")
    if code in {69, 126, 127} or (code == 66 and op in {"recent_logs", "service_status"}):
        raise Problem("unsupported_operation")
    if code:
        raise Problem("file_not_found" if op == "read_file" and code == 66 else "inspection_failed")
    if out[1]:
        raise Problem("invalid_remote_reply")
    return json.loads(out[0])


def ssh_execute(profile, request):
    op, args = request["operation"], request["args"]
    if op in READS:
        return ssh_read(profile, request)
    elif op == "restart_service":
        remote = ("test -d /run/systemd/system && test -x /usr/bin/systemctl || exit 69; "
                  "exec /usr/bin/systemctl --no-ask-password restart -- " + shlex.quote(args["unit"]))
        payload, limit = b"", TEXT_LIMIT
    elif op == "run_command":
        remote, payload, limit = "exec /bin/sh -s", args["command"].encode("utf-8"), TEXT_LIMIT
    else:
        raise Problem("unknown_operation")
    out, err, code = run_ssh(profile, remote, payload, limit)
    if code == 255 or code < 0:
        raise Problem("ssh_disconnected")
    if code == 69 and op != "run_command":
        raise Problem("unsupported_operation")
    diagnostics = {"stdout": out[0].decode("utf-8", "replace"), "stderr": err[0].decode("utf-8", "replace"),
                   "truncated": out[1] or err[1], "exit_code": code}
    if code:
        raise CommandFailed(diagnostics)
    return diagnostics
