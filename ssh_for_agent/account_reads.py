"""Fixed inspections using an already-authorized local SSH account."""
import os
import stat
import tempfile
from pathlib import Path

from .enrollment import ChatAccess, trusted_chain
from .executor import Executor
from .protocol import READS, Problem
from .transport import ssh_read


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
    access = ChatAccess(ssh_dir / "known_hosts", None, [], [])
    return Executor(state, ssh_read, access, account_reads_only=True).handle(req)
