"""Importing users from a linked server (cards 97 and 101A-105A): fetch the users its owner opened for copying, and say what an import would do here.

The other server answers /link/v1/users only on a trusted link and only while its owner has opened a copy (linkapi.copy_users). What comes back
is checked as strictly as anything else from another server: a row that cannot be used is left out and counted, never written into the file.
"""
from __future__ import annotations

import json

from . import linkclient
from .config import ALL_ROOTS

MAX_NAME = 200


class CopyError(Exception):
    """Why the other server's users could not be fetched, in words."""


def _why(status: int, body: bytes, name: str) -> str:
    try:
        reason = json.loads(body).get("reason")
    except (ValueError, AttributeError, RecursionError):
        reason = None
    if reason == "not-trusted":
        return "%s has not marked this link as one of its own, so it will not hand over its users. An administrator there can mark it." % name
    if reason == "no-copy":
        return ("%s has not opened a copy of its users for this link. An administrator there can do it on its Users page, on the row of "
                "the server user for this link; it stays open for ten minutes." % name)
    if status == 401:
        return "%s no longer accepts this server's key (it was revoked there)." % name
    if status == 404:
        return "%s runs a version of Pluteus that cannot hand over its users." % name
    return "%s answered with status %d." % (name, status)


def _scrypt_ok(stored: str) -> bool:
    """A hash this server could check a login against without being made to work hard or to run out of memory (auth.verify_password)."""
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        bytes.fromhex(salt), bytes.fromhex(key)
    except (ValueError, AttributeError):
        return False
    return (scheme == "scrypt" and 2 <= n <= 2 ** 16 and n & (n - 1) == 0 and 1 <= r <= 16 and 1 <= p <= 16
            and 16 <= len(salt) <= 128 and 32 <= len(key) <= 128)


def _row(r) -> dict | None:
    if not isinstance(r, dict):
        return None
    name, stored, roots = r.get("name"), r.get("password_hash"), r.get("roots")
    flags = [r.get("adult"), r.get("upload"), r.get("notes"), r.get("child", False)]          # an older server does not send "child"
    if not (isinstance(name, str) and 0 < len(name) <= MAX_NAME and ":" not in name and name.isprintable() and name == name.strip()):
        return None
    if not (isinstance(stored, str) and _scrypt_ok(stored)):
        return None
    if not (isinstance(roots, list) and len(roots) <= 200 and all(isinstance(x, str) and 0 < len(x) <= MAX_NAME and x.isprintable() for x in roots)):
        return None
    if not all(isinstance(f, bool) for f in flags):
        return None
    return {"name": name, "password_hash": stored, "roots": tuple(roots), "adult": flags[0], "upload": flags[1], "notes": flags[2], "child": flags[3]}


def fetch(name: str, address: str, key: str) -> tuple:
    """(users, how many entries could not be used) from the linked server `name`. Raises CopyError in words."""
    try:
        status, body = linkclient.send(address, "GET", "/link/v1/users", key)
    except linkclient.LinkError as e:
        raise CopyError(str(e))
    if status != 200:
        raise CopyError(_why(status, body, name))
    try:
        listed = json.loads(body)["users"]
    except (ValueError, KeyError, TypeError, RecursionError):
        listed = None
    if not isinstance(listed, list):
        raise CopyError("%s sent users that cannot be read." % name)
    rows = [row for row in map(_row, listed) if row]
    return rows, len(listed) - len(rows)


def plan(rows: list, local_roots, existing) -> list:
    """What importing these users does here. A library is matched by name; "every library" stays every library (102B); the others that have no
    match are dropped, listed in `dropped`. A name that is already a user here (letter case ignored, as a login would take it) is `exists` and is
    left as it is (105A). Admin is never in a row (103B); the rest of the rights come along as they are."""
    taken = {n.lower() for n in existing}
    out = []
    for r in rows:
        every = ALL_ROOTS in r["roots"]
        out.append({**r, "roots": (ALL_ROOTS,) if every else tuple(x for x in r["roots"] if x in local_roots),
                    "dropped": () if every else tuple(x for x in r["roots"] if x not in local_roots),
                    "exists": r["name"].lower() in taken})
    return out
