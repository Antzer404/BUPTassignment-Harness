"""Small time / id helpers shared across the core."""

from __future__ import annotations

import uuid
from datetime import datetime


def now_iso() -> str:
    """Local time ISO-8601 with millisecond precision and timezone offset."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def new_id(prefix: str, length: int = 12) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:length]}"
