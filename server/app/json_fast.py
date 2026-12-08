"""Fast JSON helpers powered by orjson when installed, with transparent stdlib fallback."""

from __future__ import annotations

import json
from typing import Any

from fastapi.responses import Response

try:
    import orjson as _orjson  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - fallback when optional speed-up is absent
    _orjson = None

HAS_ORJSON: bool = _orjson is not None


def loads_bytes(data: bytes | bytearray | memoryview | str) -> Any:
    """Parse UTF-8 JSON bytes/str into Python objects (raises ValueError on invalid JSON)."""
    if _orjson is not None:
        return _orjson.loads(data)
    if isinstance(data, (bytes, bytearray, memoryview)):
        return json.loads(bytes(data).decode("utf-8", errors="replace"))
    return json.loads(data)


def dumps_bytes(obj: Any, *, sort_keys: bool = False) -> bytes:
    """Serialize Python object to compact UTF-8 JSON bytes (no unnecessary ASCII escaping)."""
    if _orjson is not None:
        opts = _orjson.OPT_SORT_KEYS if sort_keys else 0
        return _orjson.dumps(obj, option=opts)
    return json.dumps(
        obj,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=sort_keys,
    ).encode("utf-8")


def dumps_str(obj: Any, *, sort_keys: bool = False) -> str:
    """Serialize Python object to compact JSON str."""
    if _orjson is not None:
        opts = _orjson.OPT_SORT_KEYS if sort_keys else 0
        return _orjson.dumps(obj, option=opts).decode("utf-8")
    return json.dumps(
        obj,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=sort_keys,
    )


class FastJSONResponse(Response):
    """Drop-in FastAPI JSONResponse backed by orjson (when installed) for 4-8x faster encoding."""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return dumps_bytes(content)
