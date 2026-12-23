"""Shared atomic filesystem write helper (single locality for mkstemp + fsync + replace)."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

__all__ = ["write_bytes_atomic", "write_text_atomic"]


def write_bytes_atomic(
    target: Path,
    data: bytes,
    *,
    prefix: str = ".sb.",
    private: bool = False,
    executable: bool = False,
) -> None:
    """Atomically write raw *data* bytes to *target* via temp file, fsync, and ``os.replace``."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            if private and executable:
                os.chmod(tmp_path, 0o700)
            elif private:
                os.chmod(tmp_path, 0o600)
            elif executable:
                os.chmod(tmp_path, 0o755)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def write_text_atomic(
    target: Path,
    content: str,
    *,
    prefix: str = ".sb.",
    private: bool = False,
    executable: bool = False,
) -> None:
    """Atomically write UTF-8 *content* to *target* via temp file, fsync, and ``os.replace``."""
    write_bytes_atomic(
        target,
        content.encode("utf-8"),
        prefix=prefix,
        private=private,
        executable=executable,
    )
