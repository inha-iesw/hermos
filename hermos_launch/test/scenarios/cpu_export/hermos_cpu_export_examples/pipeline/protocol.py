"""Atomic control/evidence files; payload transport remains ROS/HERM0S."""

import json


def write(path, value):
    """Publish one complete JSON record without exposing a partial write."""
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False) + '\n')
    temporary.replace(path)


def read(path):
    """Return a complete record, or None while the writer has not created it."""
    return json.loads(path.read_text()) if path.exists() else None
