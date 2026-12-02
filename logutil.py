"""Tee stdout/stderr to a log file AND the terminal.

Every existing print(...) is captured — no call-site changes needed.
"""

from __future__ import annotations

import atexit
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, TextIO

_active: Optional["RunLog"] = None


class _Tee:
    """Write the same bytes to several streams (terminal + log file)."""

    def __init__(self, *streams: TextIO):
        self.streams = streams

    def write(self, data):
        for s in self.streams:
            try:
                s.write(data)
                s.flush()
            except Exception:
                pass
        return len(data) if isinstance(data, str) else 0

    def flush(self):
        for s in self.streams:
            try:
                s.flush()
            except Exception:
                pass

    def isatty(self):
        return any(getattr(s, "isatty", lambda: False)() for s in self.streams)

    def fileno(self):
        # some libs ask for fileno on stdout; prefer the real terminal
        for s in self.streams:
            if hasattr(s, "fileno"):
                try:
                    return s.fileno()
                except Exception:
                    continue
        raise OSError("tee has no fileno")


class RunLog:
    def __init__(self, path: Path, stdout_orig, stderr_orig, file_handle: TextIO):
        self.path = path
        self._stdout_orig = stdout_orig
        self._stderr_orig = stderr_orig
        self._file = file_handle

    def close(self) -> None:
        try:
            sys.stdout = self._stdout_orig
            sys.stderr = self._stderr_orig
        except Exception:
            pass
        try:
            self._file.write(
                f"\n----- log closed {datetime.now().isoformat(timespec='seconds')} -----\n"
            )
            self._file.close()
        except Exception:
            pass


def _log_dir() -> Path:
    try:
        import config as _cfg
        d = getattr(_cfg, "LOG_DIR", "logs") or "logs"
    except Exception:
        d = "logs"
    p = Path(d)
    if not p.is_absolute():
        p = Path(__file__).resolve().parent / p
    p.mkdir(parents=True, exist_ok=True)
    return p


def logging_enabled() -> bool:
    try:
        import config as _cfg
        return bool(getattr(_cfg, "LOG_TO_FILE", True))
    except Exception:
        return True


def start_run_log(prefix: str = "run") -> Optional[Path]:
    """Start teeing stdout+stderr to logs/<prefix>-<timestamp>.log.

    Idempotent: a second call is a no-op and returns the existing path.
    Returns the log file path, or None if file logging is disabled.
    """
    global _active
    if _active is not None:
        return _active.path
    if not logging_enabled():
        return None

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = _log_dir() / f"{prefix}-{stamp}.log"
    fh = open(path, "a", encoding="utf-8", buffering=1)  # line-buffered
    fh.write(f"----- log started {datetime.now().isoformat(timespec='seconds')} -----\n")
    fh.write(f"command: {' '.join(sys.argv)}\n")
    fh.write(f"{'=' * 60}\n")
    fh.flush()

    stdout_orig, stderr_orig = sys.stdout, sys.stderr
    sys.stdout = _Tee(stdout_orig, fh)
    sys.stderr = _Tee(stderr_orig, fh)

    _active = RunLog(path, stdout_orig, stderr_orig, fh)
    atexit.register(_shutdown)
    # print AFTER tee is installed so the path lands in both places
    print(f"→ logging to: {path}", flush=True)
    return path


def current_log_path() -> Optional[Path]:
    return _active.path if _active else None


def _shutdown() -> None:
    global _active
    if _active is not None:
        _active.close()
        _active = None
