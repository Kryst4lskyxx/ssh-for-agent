import base64
import glob
import hashlib
import os
import re
import shlex
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from .protocol import NAME, Problem, valid

UNIT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,180}\.service")
HOST = re.compile(r"[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}")
LOGIN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
KEY_TYPES = {"ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521"}


def trusted_chain(path):
    for parent in [path, *path.parents]:
        info = parent.lstat()
        sticky_root = info.st_uid == 0 and stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX
        if info.st_uid not in {0, os.getuid()} or (info.st_mode & 0o022 and not sticky_root):
            raise Problem("unsafe_local_path")


def private_dir(path):
    path = path.expanduser().resolve()
    trusted_chain(path.parent)
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Problem("state_must_be_private")
    return path


def clean_path(value):
    return (isinstance(value, str) and value.startswith("/") and len(value) <= 4096
            and all(part not in {"", ".", ".."} for part in value.split("/")[1:])
            and all(ord(ch) >= 32 and ord(ch) != 127 for ch in value))


def alias_config(directory: Path, source: Path) -> Path:
    """Snapshot declarative user config. Never run Match exec on an agent-selected alias."""
    sources: dict[Path, Path] = {}
    allowed = {"host", "hostname", "user", "port", "identityfile", "proxycommand", "proxyjump"}

    def snapshot(path: Path, parents: set[Path]) -> Path:
        path = path.resolve(strict=True)
        if path in parents or len(parents) > 12 or len(sources) > 256:
            raise Problem("unsupported_alias_config")
        if path in sources:
            return sources[path]
        trusted_chain(path)
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise Problem("unsupported_alias_config")
        dest = directory / str(len(sources))
        sources[path] = dest
        lines = []
        for line in path.read_text().splitlines():
            field = re.match(r"^\s*([A-Za-z]+)(?:\s*=\s*|\s+)(.*)$", line)
            if not field:
                continue
            option, value = field[1].lower(), field[2]
            if option == "match":
                raise Problem("unsupported_alias_match")
            if option == "include":
                for pattern in shlex.split(value, comments=True):
                    if "%" in pattern or "$" in pattern:
                        raise Problem("unsupported_alias_config")
                    pattern_path = Path(pattern).expanduser()
                    if not pattern_path.is_absolute():
                        pattern_path = Path.home() / ".ssh" / pattern_path
                    for entry in sorted(glob.glob(str(pattern_path))):
                        included = snapshot(Path(entry), parents | {path})
                        lines.append(f'Include "{included}"')
            elif option in allowed:
                lines.append(line)
        dest.write_text("\n".join(lines) + "\n")
        return dest

    return snapshot(source, set()) if source.exists() else Path("/dev/null")


@dataclass
class Target:
    name: str
    host: str
    user: str
    port: int
    identities: list[str]
    host_key: str
    roots: list[str]
    services: list[str]
    trust_file: str | None = None

    def fingerprint(self):
        raw = base64.b64decode(self.host_key.split()[1], validate=True)
        return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def resolve_target(opts, *, identity_dir=None, known_hosts=None):
    if not valid(NAME, opts.name):
        raise Problem("invalid_target")
    if opts.alias:
        if not valid(NAME, opts.alias) or opts.identity or opts.port:
            raise Problem("invalid_alias_options")
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            config_args = []
            if known_hosts is not None:
                cfg = alias_config(Path(tmp), Path.home() / ".ssh/config")
                config_args = ["-F", str(cfg)]
            probe = subprocess.run(["/usr/bin/ssh", "-G", "-T", *config_args, opts.alias],
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        if probe.returncode:
            raise Problem("alias_resolution_failed")
        config: dict[str, list[str]] = {}
        for line in probe.stdout.splitlines():
            key, _, value = line.partition(" ")
            config.setdefault(key, []).append(value)
        if any(config.get(k, ["none"])[0] != "none" for k in ("proxycommand", "proxyjump")):
            raise Problem("proxy_alias_unsupported")
        host, user = config["hostname"][0], config["user"][0]
        port = int(config["port"][0])
        candidates = config.get("identityfile", [])
    else:
        if not opts.identity or opts.destination.count("@") != 1:
            raise Problem("destination_and_identity_required")
        user, host = opts.destination.split("@")
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        port = opts.port if opts.port is not None else 22
        candidates = [opts.identity]
    if opts.alias and host == opts.alias and not valid(HOST, host):
        raise Problem("ssh_alias_not_configured")
    if not valid(HOST, host) or not valid(LOGIN, user) or not 1 <= port <= 65535:
        raise Problem("invalid_destination")
    identities = []
    for candidate in candidates:
        path = Path(candidate).expanduser()
        if known_hosts is not None:
            if not clean_path(str(path)) or any(c in str(path) for c in ("%", "$")):
                raise Problem("invalid_identity_path")
            path = path.resolve()
            if ((identity_dir is not None and not path.is_relative_to(identity_dir))
                    or any(c in str(path) for c in ("%", "$"))):
                raise Problem("identity_outside_allowed_directory")
        else:
            path = path.resolve()
        if not path.is_file():
            continue
        trusted_chain(path)
        info = path.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
            raise Problem("identity_must_be_private")
        identities.append(str(path))
    account_agent = known_hosts is not None and identity_dir is None and opts.alias and os.environ.get("SSH_AUTH_SOCK")
    if not identities and not account_agent:
        raise Problem("missing_identity")
    if not all(clean_path(root) for root in opts.root) or not all(valid(UNIT, u) for u in opts.service):
        raise Problem("invalid_read_scope")
    key = (trusted_host_key(host, port, known_hosts) if known_hosts is not None else opts.host_key).split()
    if len(key) < 2 or key[0] not in KEY_TYPES:
        raise Problem("invalid_host_key")
    host_key = " ".join(key[:2])
    checked = subprocess.run(["/usr/bin/ssh-keygen", "-lf", "-"], input=host_key + "\n",
                             text=True, capture_output=True, timeout=5)
    if checked.returncode:
        raise Problem("invalid_host_key")
    return Target(opts.name, host, user, port, identities, host_key, opts.root, opts.service)


def trusted_host_key(host, port, known_hosts, *, pinned=None):
    if not known_hosts.is_file():
        raise Problem("host_key_not_trusted")
    trusted_chain(known_hosts.resolve(strict=True))
    lookup = host if port == 22 else f"[{host}]:{port}"
    found = subprocess.run(["/usr/bin/ssh-keygen", "-F", lookup, "-f", str(known_hosts)],
                           capture_output=True, text=True, timeout=5)
    keys = []
    revoked = set()
    for line in found.stdout.splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) >= 4 and fields[0] == "@revoked" and fields[2] in KEY_TYPES:
            revoked.add(" ".join(fields[2:4]))
        elif len(fields) >= 3 and fields[1] in KEY_TYPES:
            keys.append(" ".join(fields[1:3]))
    if found.returncode:
        raise Problem("host_key_not_trusted")
    keys = [key for key in keys if key not in revoked]
    if pinned in revoked or (not keys and revoked):
        raise Problem("host_key_revoked")
    if not keys:
        raise Problem("host_key_not_trusted")
    if pinned is not None:
        if pinned not in keys:
            raise Problem("host_key_changed")
        return pinned
    return next((k for k in keys if k.startswith("ssh-ed25519 ")), keys[0])


@dataclass
class ChatAccess:
    known_hosts: Path
    identity_dir: Path | None
    roots: list[str]
    services: list[str]

    def resolve(self, req):
        name = req["target"]
        direct = "@" in name
        identity = req.get("identity")
        port = req.get("port")
        if direct:
            if not isinstance(identity, str) or not identity.startswith(("/", "~/")):
                raise Problem("destination_and_identity_required")
            if port is not None and (type(port) is not int or not 1 <= port <= 65535):
                raise Problem("invalid_destination")
        elif "identity" in req or "port" in req:
            raise Problem("invalid_alias_options")
        opts = SimpleNamespace(name="direct" if direct else name, alias=None if direct else name,
                               destination=name, port=port, identity=identity, root=self.roots, service=self.services)
        target = resolve_target(opts, identity_dir=self.identity_dir, known_hosts=self.known_hosts)
        target.name = name
        target.trust_file = str(self.known_hosts)
        return target
