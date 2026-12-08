"""Client-owned device id (contract/config-file.md "Device id"): a random lowercase UUID, persisted outside the config."""
import re
import uuid
from pathlib import Path

CANONICAL = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def load_device_id(state_dir: str | Path) -> str:
    """Keep a valid persisted id, else generate one and write it atomically."""
    path = Path(state_dir) / "device.id"
    try:
        current = path.read_text().rstrip("\n")
    except OSError:
        current = ""
    if CANONICAL.fullmatch(current):
        return current
    path.parent.mkdir(parents=True, exist_ok=True)
    new = str(uuid.uuid4())  # lowercase canonical
    tmp = path.with_suffix(".tmp")
    tmp.write_text(new + "\n")
    tmp.replace(path)
    return new
