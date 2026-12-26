"""Reading a request body with a hard size limit.

Starlette's `request.body()` buffers the WHOLE stream before anyone can look at its size, and a chunked upload has no
Content-Length to check, so a client could make the server hold gigabytes. `read_limited` stops reading as soon as the limit is
passed, so the cost of a refused body is bounded by the limit.
"""
from __future__ import annotations

import json

from starlette.responses import JSONResponse


async def read_limited(request, limit: int):
    """The body as bytes, or None when it is larger than `limit` (nothing more is read after that)."""
    try:
        if int(request.headers.get("content-length", "0") or 0) > limit:
            return None
    except ValueError:
        return None
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def read_place(request, timed: bool = False):
    """((locator, percent), None) from the JSON a reader or player saves its place with, or (None, the answer that says what is wrong).
    timed: a place that comes from another server, which also says when it was saved: ((locator, percent, that time), None)."""
    if "application/json" not in request.headers.get("content-type", ""):
        return None, JSONResponse({"error": "a JSON body is required"}, 415)
    raw = await read_limited(request, 8192)
    if raw is None:
        return None, JSONResponse({"error": "body too large"}, 413)
    try:
        data = json.loads(raw)
        locator, percent = data["locator"], float(data["percent"])
        when = float(data["updated"]) if timed else None
        str(locator).encode("utf-8")                            # half a character (a lone surrogate) cannot be stored
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return None, JSONResponse({"error": "expected {locator, percent%s}" % (", updated" if timed else "")}, 400)
    if not isinstance(locator, str) or not locator or len(locator) > 2048 or percent != percent or (timed and not 0 < when < 4e9):
        return None, JSONResponse({"error": "invalid locator, percent or time"}, 400)
    return ((locator, percent, when) if timed else (locator, percent)), None
