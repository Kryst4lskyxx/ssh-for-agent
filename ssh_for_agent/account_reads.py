"""Fixed inspections using an already-authorized local SSH account."""
import json
import os
import shlex
import stat
import tempfile
from functools import partial
from pathlib import Path

from .enrollment import HOST, LOGIN, ChatAccess, trusted_chain
from .executor import Executor
from .protocol import READS, Problem, valid
from .transport import ssh_read


def shell_shortcut(name):
    # Read only literal alias declarations. Never source a startup file or run a shell.
    shell = Path(os.environ.get("SHELL", "")).name
    files = (".bashrc", ".bash_profile") if shell == "bash" else (".zshrc", ".bashrc")
    prefix = "alias " + name + "="
    definitions = []
    for filename in files:
        path = Path.home() / filename
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith(prefix):
                continue
            trusted_chain(path.resolve(strict=True))
            declaration = shlex.split(line, comments=True)
            if len(declaration) != 2:
                raise Problem("unsupported_ssh_shortcut")
            definitions.append(declaration[1].split("=", 1)[1])
    if not definitions:
        return None
    if len(set(definitions)) != 1:
        raise Problem("ambiguous_ssh_shortcut")
    words = shlex.split(definitions[0])
    if not words or words.pop(0) not in {"ssh", "/usr/bin/ssh"}:
        raise Problem("unsupported_ssh_shortcut")
    options: dict[str, str] = {}
    while len(words) >= 2 and words[0] in {"-i", "-l", "-p"}:
        flag, value = words[:2]
        if flag in options:
            raise Problem("unsupported_ssh_shortcut")
        options[flag] = value
        del words[:2]
    if (len(words) > 1 or (words and not valid(HOST, words[0]))
            or not valid(LOGIN, options.get("-l")) or not options.get("-i")):
        raise Problem("unsupported_ssh_shortcut")
    return options, (words[0] if words else None)


class AccountAccess(ChatAccess):
    earlier_trust: tuple[str, int, str] | None = None

    def resolve(self, req):
        name = req["target"]
        shortcut = shell_shortcut(name) if "@" not in name else None
        if shortcut is None:
            if "host" in req:
                raise Problem("unknown_ssh_shortcut")
            connection = req
        else:
            if "identity" in req or "port" in req:
                raise Problem("invalid_alias_options")
            options, fixed_host = shortcut
            host = req.get("host", fixed_host)
            if not host:
                raise Problem("ssh_shortcut_needs_host")
            if not valid(HOST, host) or (fixed_host and fixed_host != host):
                raise Problem("invalid_shortcut_host")
            connection = {"target": options["-l"] + "@" + host, "identity": options["-i"]}
            if "-p" in options:
                if not options["-p"].isascii() or not options["-p"].isdecimal():
                    raise Problem("invalid_destination")
                connection["port"] = int(options["-p"])
        try:
            target = super().resolve(connection)
        except Problem as exc:
            if str(exc) != "host_key_not_trusted" or self.earlier_trust is None:
                raise
            host, port, path = self.earlier_trust
            target = ChatAccess(Path(path), None, [], []).resolve(connection)
            if (target.host, target.port) != (host, port):
                raise Problem("host_key_not_trusted") from None
        target.name = name
        return target


def handle(req):
    if req["kind"] != "status" and req["operation"] not in READS:
        raise Problem("approval_executor_required")
    # A sticky shared temp directory is safe once the private child is owned by us.
    parent = Path(tempfile.gettempdir()).resolve(strict=True)
    trusted_chain(parent)
    state = parent / f"ssh-for-agent-reads-{os.getuid()}"
    state.mkdir(mode=0o700, exist_ok=True)
    info = state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Problem("read_history_must_be_private")
    ssh_dir = Path.home() / ".ssh"
    known_hosts = os.environ.get("SSH_FOR_AGENT_READ_KNOWN_HOSTS")
    trust_file = Path(known_hosts).expanduser() if known_hosts else ssh_dir / "known_hosts"
    if not trust_file.is_absolute():
        raise Problem("invalid_host_trust_path")
    access = AccountAccess(trust_file.resolve(), None, [], [])
    executor = Executor(state, partial(ssh_read, resolve_file_path=True), access, account_reads_only=True)
    if req["kind"] == "status":
        return executor.handle(req)
    selector = json.dumps([req.get(k) for k in ("target", "host", "identity", "port")])
    with executor.database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS read_trust(
            selector TEXT PRIMARY KEY, host TEXT NOT NULL, port INTEGER NOT NULL, path TEXT NOT NULL)""")
        if not known_hosts:
            row = db.execute("SELECT host,port,path FROM read_trust WHERE selector=?", (selector,)).fetchone()
            if row:
                access.earlier_trust = (row["host"], row["port"], row["path"])
    answer = executor.handle(req)
    if known_hosts and answer["status"] == "succeeded":
        with executor.database() as db:
            profile = executor.lookup(db, req["id"]).profile
            if profile and profile.trust_file == str(access.known_hosts):
                db.execute("INSERT OR REPLACE INTO read_trust VALUES (?,?,?,?)",
                           (selector, profile.host, profile.port, profile.trust_file))
    return answer
