import base64
import hashlib
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .protocol import NAME, Problem, valid

UNIT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,180}\.service")
HOST = re.compile(r"[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}")
LOGIN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")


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

    def fingerprint(self):
        raw = base64.b64decode(self.host_key.split()[1], validate=True)
        return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def resolve_target(opts):
    if not valid(NAME, opts.name):
        raise Problem("invalid_target")
    if opts.alias:
        if not valid(NAME, opts.alias) or opts.identity or opts.port:
            raise Problem("invalid_alias_options")
        text = subprocess.check_output(["/usr/bin/ssh", "-G", opts.alias], text=True, timeout=10)
        config: dict[str, list[str]] = {}
        for line in text.splitlines():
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
    if not valid(HOST, host) or not valid(LOGIN, user) or not 1 <= port <= 65535:
        raise Problem("invalid_destination")
    identities = []
    for candidate in candidates:
        path = Path(candidate).expanduser()
        if not path.is_absolute() or not path.is_file():
            continue
        path = path.resolve(strict=True)
        trusted_chain(path)
        info = path.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
            raise Problem("identity_must_be_private")
        identities.append(str(path))
    if not identities:
        raise Problem("missing_identity")
    if not all(clean_path(root) for root in opts.root) or not all(valid(UNIT, u) for u in opts.service):
        raise Problem("invalid_read_scope")
    key = opts.host_key.split()
    if len(key) < 2 or key[0] not in {"ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256",
                                       "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521"}:
        raise Problem("invalid_host_key")
    host_key = " ".join(key[:2])
    checked = subprocess.run(["/usr/bin/ssh-keygen", "-lf", "-"], input=host_key + "\n",
                             text=True, capture_output=True, timeout=5)
    if checked.returncode:
        raise Problem("invalid_host_key")
    return Target(opts.name, host, user, port, identities, host_key, opts.root, opts.service)
