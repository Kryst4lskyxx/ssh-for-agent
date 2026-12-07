import asyncio
import ctypes
import fcntl
import json
import os
import socket
import sqlite3
import stat
import struct
import sys

from .enrollment import trusted_chain
from .protocol import REQUEST_LIMIT, Problem, encode, result


def peer_uid(sock):
    if sys.platform == "darwin":
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        if ctypes.CDLL(None).getpeereid(sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)):
            raise OSError("peer credentials unavailable")
        return uid.value
    if sys.platform.startswith("linux"):
        fmt = "iII"  # struct ucred: pid, uid, gid
        raw = sock.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERCRED"), struct.calcsize(fmt))
        return struct.unpack(fmt, raw)[1]
    raise Problem("unsupported_operator_platform")


async def serve(executor, path, agent_uid):
    if agent_uid in {0, os.getuid()}:
        raise Problem("separate_agent_account_required")
    parent = path.parent.resolve(strict=True)
    trusted_chain(parent)
    info = parent.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise Problem("socket_directory_must_be_operator_owned")
    path = parent / path.name
    slots = asyncio.Semaphore(8)

    async def handle(reader, writer):
        try:
            if peer_uid(writer.get_extra_info("socket")) != agent_uid or slots.locked():
                return
            async with slots:
                req = {}
                try:
                    line = await asyncio.wait_for(reader.readline(), 5)
                    if len(line) > REQUEST_LIMIT or not line.endswith(b"\n"):
                        raise Problem("invalid_frame")
                    parsed = json.loads(line)
                    if not isinstance(parsed, dict):
                        raise Problem("invalid_frame")
                    req = parsed
                    answer = await asyncio.to_thread(executor.handle, req)
                except (ValueError, RecursionError, asyncio.TimeoutError):
                    answer = result(req, "failed", "stop", "invalid_request")
                except (OSError, sqlite3.Error):
                    answer = result(req, "outcome_unknown", "query_status", "executor_storage_error")
                writer.write(encode(answer))
                await asyncio.wait_for(writer.drain(), 5)
        finally:
            writer.close()

    with (parent / (path.name + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.path.lexists(path):
            stale = path.lstat()
            if not stat.S_ISSOCK(stale.st_mode) or stale.st_uid != os.getuid():
                raise Problem("unsafe_socket_path")
            path.unlink()
        # Bind ourselves so asyncio cannot remove a pre-existing path.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.bind(str(path))
            try:
                sock.listen(16)
                sock.setblocking(False)
                os.chmod(path, 0o666)  # Peer credentials authorize every accepted connection.
                async with await asyncio.start_unix_server(handle, sock=sock, limit=REQUEST_LIMIT) as server:
                    await server.serve_forever()
            finally:
                path.unlink(missing_ok=True)
