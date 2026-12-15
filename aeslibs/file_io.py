"""Write user-facing GUI files without exposing incomplete replacements."""
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile


def _replace_atomically(filename, writer):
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
            writer(stream)
            stream.flush()
            os.fsync(stream.fileno())

        if target.exists():
            os.chmod(temporary, stat.S_IMODE(target.stat().st_mode))
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_json_atomically(filename, data, *, indent=4):
    """Write complete JSON before replacing the existing file."""
    _replace_atomically(filename, lambda stream: json.dump(data, stream, indent=indent))


def write_text_atomically(filename, content):
    """Write complete UTF-8 text before replacing the existing file."""
    _replace_atomically(filename, lambda stream: stream.write(content))


def create_json_if_absent(filename, data, *, indent=4):
    """Create JSON exclusively; remove an incomplete new file on failure."""
    payload = json.dumps(data, indent=indent)
    target = Path(filename)
    created = False
    completed = False
    try:
        with target.open("x", encoding="utf-8") as stream:
            created = True
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        completed = True
    finally:
        if created and not completed:
            target.unlink(missing_ok=True)
