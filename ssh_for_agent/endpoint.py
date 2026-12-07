"""System service address shared by the operator and its authorized agent."""
import os
import stat
from pathlib import Path

from .protocol import Problem


def default_socket(agent_uid: int) -> Path:
    return Path("/var/run") / f"ssh-for-agent-{agent_uid}.sock"


def service_socket(agent_uid: int) -> str:
    path = default_socket(agent_uid)
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise Problem("on_demand_service_not_installed") from None
    parent = path.parent.stat()
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or parent.st_uid != 0 or parent.st_mode & 0o002
            or (os.getuid() != 0 and os.access(path.parent, os.W_OK))):
        raise Problem("unsafe_service_socket")
    return str(path)
