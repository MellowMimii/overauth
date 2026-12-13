"""Private, no-follow output helpers for configs and audit records."""

import os
import stat
from pathlib import Path


def write_private_text(path, text, overwrite=False):
    path = Path(path).expanduser().absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT
    flags |= os.O_NONBLOCK
    flags |= 0 if overwrite else os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(f"refusing to write non-regular output file: {path}")
        os.fchmod(descriptor, 0o600)
        if overwrite:
            os.ftruncate(descriptor, 0)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            stream.write(text)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    return path
