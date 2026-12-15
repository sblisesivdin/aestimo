"""Write GUI JSON files without exposing partially written replacements."""

import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile


def write_json_atomically(filename, data, *, indent=4):
    """Replace a JSON file only after a complete UTF-8 write.

    Keep an existing symlink pointing at its original destination, and retain
    permissions when replacing an existing file.
    """
    target = Path(filename)
    if target.is_symlink():
        target = target.resolve()

    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(target.parent),
            prefix=f".{target.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, indent=indent)
            stream.flush()
            os.fsync(stream.fileno())

        if target.exists():
            os.chmod(temporary, stat.S_IMODE(target.stat().st_mode))
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
