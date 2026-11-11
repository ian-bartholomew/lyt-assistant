"""Migration lock: stdlib only, so it imports under any python3 (3.9+)."""

import os
import sys
from pathlib import Path

LOCK_NAME = "migration.lock"


class MigrationLockedError(RuntimeError):
    pass


def lock_path(state_dir: Path) -> Path:
    return Path(state_dir) / LOCK_NAME


def acquire(state_dir: Path) -> Path:
    path = lock_path(state_dir)
    fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, str(os.getpid()).encode("ascii"))
    finally:
        os.close(fd)
    return path


def release(state_dir: Path) -> None:
    try:
        lock_path(state_dir).unlink()
    except FileNotFoundError:
        pass


def lock_status(state_dir: Path) -> str:
    """Return "none", "live" or "stale"."""
    path = lock_path(state_dir)
    try:
        text = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return "none"
    except (OSError, UnicodeDecodeError):
        return "stale"
    if not text.isascii() or not text.isdigit():
        return "stale"
    pid = int(text)
    if pid <= 0:
        return "stale"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "stale"
    except PermissionError:
        return "live"
    except OverflowError:
        return "stale"
    return "live"


def exit_if_locked(state_dir: Path, script: str) -> None:
    status = lock_status(state_dir)
    if status != "none":
        print(
            "%s: meetings migration lock present at %s (%s); not running."
            % (script, lock_path(state_dir), status),
            file=sys.stderr,
        )
        sys.exit(3)
