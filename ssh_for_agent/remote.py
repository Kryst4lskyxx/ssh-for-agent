"""Fixed read operations sent to the enrolled host. Uses the remote Python standard library."""
import json
import os
import stat
import subprocess
import sys

LIMIT = 16384
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "SYSTEMD_PAGER": "cat"}


def text_data(buf, limit=LIMIT):
    return {"text": buf[:limit].decode("utf-8", "replace"), "truncated": len(buf) > limit}


def read_file(path, max_bytes=LIMIT):
    # Resolve every directory relative to its open parent, including the enrolled root.
    parts = path.split("/")[1:]
    if not path.startswith("/") or any(p in {"", ".", ".."} for p in parts):
        raise ValueError("invalid path")
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open("/", directory)
    try:
        for part in parts[:-1]:
            child = os.open(part, directory, dir_fd=parent)
            os.close(parent)
            parent = child
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
        if sys.platform.startswith("linux"):
            # Inspect even device nodes without opening a device for I/O.
            handle = os.open(parts[-1], getattr(os, "O_PATH") | os.O_NOFOLLOW, dir_fd=parent)
            try:
                if not stat.S_ISREG(os.fstat(handle).st_mode):
                    raise ValueError("regular files only")
                fd = os.open("/proc/self/fd/" + str(handle), os.O_RDONLY | os.O_NONBLOCK)
            finally:
                os.close(handle)
        else:
            if not stat.S_ISREG(os.stat(parts[-1], dir_fd=parent, follow_symlinks=False).st_mode):
                raise ValueError("regular files only")
            fd = os.open(parts[-1], flags, dir_fd=parent)
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise ValueError("regular files only")
            return text_data(f.read(max_bytes + 1), max_bytes)
    finally:
        os.close(parent)


def systemd(op, unit, entries=100):
    if not os.path.isdir("/run/systemd/system"):
        sys.exit(69)
    if op == "service_status":
        cmd = ["systemctl", "--no-pager", "show", "--property=LoadState,ActiveState", "--", unit]
    else:
        cmd = ["journalctl", "--no-pager", "--quiet", "-n", str(entries), "--unit=" + unit]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV) as p:
        assert p.stdout is not None
        buf = p.stdout.read(LIMIT + 1)
        if len(buf) > LIMIT:
            p.kill()
        if p.wait() and len(buf) <= LIMIT:
            sys.exit(65)
    if op == "recent_logs":
        return text_data(buf)
    props = dict(line.split("=", 1) for line in buf.decode().splitlines())
    return {"load_state": props["LoadState"], "active_state": props["ActiveState"]}


def main():
    req = json.load(sys.stdin)
    op, args = req["operation"], req["args"]
    if op == "read_file":
        path = args["path"]
        if req.get("resolve_file_path") is True:
            # Existing-account reads follow the caller's named file. The managed executor
            # omits this flag and checks every original component against symlink traversal.
            path = os.path.realpath(path)
        data = read_file(path, args.get("max_bytes", LIMIT))
    elif op == "disk_usage":
        fs = os.statvfs("/")
        data = {"total_bytes": fs.f_blocks * fs.f_frsize, "available_bytes": fs.f_bavail * fs.f_frsize}
    elif op in {"recent_logs", "service_status"}:
        data = systemd(op, args["unit"], args.get("entries", 100))
    else:
        sys.exit(65)
    print(json.dumps(data))


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError:
        sys.exit(66)
    except (OSError, ValueError, KeyError):
        sys.exit(65)
