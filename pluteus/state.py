"""Persistent state: login sessions, reading progress and per-user preferences (SQLite, WAL).

Unlike the metadata cache this is NOT disposable: reading progress matters. A damaged file is set
aside (never deleted) and a new one started, and backup() makes dated copies with SQLite's online
backup API (safe while the server runs). With no data_dir the state lives in memory and is lost on restart.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import threading
import time

from .dbutil import open_database

log = logging.getLogger("pluteus.state")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, pwfp TEXT NOT NULL,
    created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS progress (
    username TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL,
    locator TEXT NOT NULL, percent REAL NOT NULL, updated REAL NOT NULL,
    PRIMARY KEY (username, root, path));
CREATE INDEX IF NOT EXISTS progress_recent ON progress (username, updated DESC);
CREATE TABLE IF NOT EXISTS prefs (username TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS playqueue (username TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS dismissed (
    username TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (username, root, path));
CREATE TABLE IF NOT EXISTS devices (
    token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, pwfp TEXT NOT NULL,
    first_seen REAL NOT NULL, last_seen REAL NOT NULL, last_ip TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS appkeys (username TEXT PRIMARY KEY, secret TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS linkkeys (
    username TEXT PRIMARY KEY, key_hash TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL, created REAL NOT NULL, last_seen REAL);
CREATE TABLE IF NOT EXISTS linkinvites (username TEXT PRIMARY KEY, code_hash TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS linkcopy (username TEXT PRIMARY KEY, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS linkedservers (
    name TEXT PRIMARY KEY, address TEXT NOT NULL, blob BLOB NOT NULL, key_id TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS linkedseen (name TEXT NOT NULL, username TEXT NOT NULL, PRIMARY KEY (name, username));
CREATE TABLE IF NOT EXISTS linkedtrust (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS linkedprogress (
    username TEXT NOT NULL, name TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL, adult INTEGER NOT NULL, pages INTEGER NOT NULL,
    locator TEXT NOT NULL DEFAULT '', percent REAL NOT NULL DEFAULT 0, updated REAL NOT NULL DEFAULT 0, dismissed REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (username, name, root, path));
CREATE TABLE IF NOT EXISTS linkedsent (
    username TEXT NOT NULL, name TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL, sent REAL NOT NULL,
    PRIMARY KEY (username, name, root, path));
CREATE TABLE IF NOT EXISTS streams (username TEXT NOT NULL, name TEXT NOT NULL, blob BLOB NOT NULL, key_id TEXT NOT NULL, created REAL NOT NULL,
    PRIMARY KEY (username, name));
CREATE TABLE IF NOT EXISTS shelves (
    username TEXT NOT NULL, shelf TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL, is_dir INTEGER NOT NULL,
    rank REAL NOT NULL, added REAL NOT NULL, PRIMARY KEY (username, shelf, root, path));
CREATE TABLE IF NOT EXISTS bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL,
    position REAL NOT NULL, note TEXT NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS bookmarks_file ON bookmarks (username, root, path);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL, name TEXT NOT NULL, comment TEXT NOT NULL, items TEXT NOT NULL,
    created REAL NOT NULL, changed REAL NOT NULL);
CREATE INDEX IF NOT EXISTS playlists_user ON playlists (username);
CREATE TABLE IF NOT EXISTS kosync (
    username TEXT NOT NULL, document TEXT NOT NULL, progress TEXT NOT NULL, percentage REAL NOT NULL,
    device TEXT NOT NULL, device_id TEXT NOT NULL, timestamp REAL NOT NULL, PRIMARY KEY (username, document));
CREATE TABLE IF NOT EXISTS kobo_books (
    username TEXT NOT NULL, book TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY (username, book));
CREATE TABLE IF NOT EXISTS kobo_sent (
    username TEXT NOT NULL, book TEXT NOT NULL, sent REAL NOT NULL, removed REAL, PRIMARY KEY (username, book));
CREATE TABLE IF NOT EXISTS kobo_state (
    username TEXT NOT NULL, book TEXT NOT NULL, data TEXT NOT NULL, updated REAL NOT NULL, PRIMARY KEY (username, book));
"""

MIN_SONG_SECONDS = 20           # a song heard for less than this was passed on the way (skipped), not one to pick up again
_SONG_TYPES = (".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".wav", ".wma")      # an audiobook (.m4b) keeps its place however short


def passing_by(path: str, locator: str) -> bool:
    """True for a saved position that only records a skipped song: a song with fewer than MIN_SONG_SECONDS played. Such a row stays out of
    "pick up where you left off" (the home page and the Subsonic resume), so skipping through an album does not fill the list with its songs."""
    if os.path.splitext(path)[1].lower() not in _SONG_TYPES or not (locator or "").startswith("t:"):
        return False
    try:
        return float(locator[2:]) < MIN_SONG_SECONDS
    except ValueError:
        return False


class StateDB:
    def __init__(self, data_dir: str = ""):
        self.persistent = bool(data_dir)
        self.path = os.path.join(data_dir, "state.sqlite3") if data_dir else ":memory:"
        self._lock = threading.Lock()
        # Counts every write that removes login sessions (logout, expiry, "sign out everywhere", a removed user). The session
        # look-up cache in sessions.py compares it and drops what it remembers when it has moved, so such a write is in force
        # at once whichever code path made it.
        self.session_epoch = 0
        self._db = open_database(self.path, SCHEMA, quick_check=True, log=log)
        if not self.persistent:
            log.warning("no data_dir configured: sessions and reading progress are kept in memory "
                        "and will be lost when the server restarts")

    def _one(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def _all(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _write(self, sql, args=()):
        with self._lock, self._db:
            return self._db.execute(sql, args).rowcount

    # ---- sessions ---------------------------------------------------------------
    def create_session(self, token_hash: str, username: str, pwfp: str, ttl: float, now=None) -> None:
        now = time.time() if now is None else now
        self._write("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?)",
                    (token_hash, username, pwfp, now, now, now + ttl))

    def get_session(self, token_hash: str, now=None):
        """{'username','pwfp','last_seen','expires'} or None; an expired session is deleted."""
        now = time.time() if now is None else now
        row = self._one("SELECT username, pwfp, last_seen, expires FROM sessions WHERE token_hash=?",
                        (token_hash,))
        if row is None:
            return None
        if row[3] <= now:
            self.delete_session(token_hash)
            return None
        return {"username": row[0], "pwfp": row[1], "last_seen": row[2], "expires": row[3]}

    def touch_session(self, token_hash: str, ttl: float, now=None) -> None:
        now = time.time() if now is None else now
        self._write("UPDATE sessions SET last_seen=?, expires=? WHERE token_hash=?", (now, now + ttl, token_hash))

    def _drop_sessions(self, where: str, args: tuple) -> int:
        with self._lock, self._db:
            self.session_epoch += 1
            return self._db.execute("DELETE FROM sessions WHERE " + where, args).rowcount

    def delete_session(self, token_hash: str) -> None:
        self._drop_sessions("token_hash=?", (token_hash,))

    def delete_user_sessions(self, username: str) -> int:
        return self._drop_sessions("username=?", (username,))

    def purge_expired(self, now=None) -> int:
        now = time.time() if now is None else now
        return self._drop_sessions("expires<=?", (now,))

    # ---- known devices: browsers that have logged in successfully before ----------------------------------------
    def remember_device(self, token_hash: str, username: str, pwfp: str, ip: str, now=None) -> None:
        now = time.time() if now is None else now
        with self._lock, self._db:
            row = self._db.execute("SELECT first_seen FROM devices WHERE token_hash=?", (token_hash,)).fetchone()
            self._db.execute("INSERT OR REPLACE INTO devices VALUES (?,?,?,?,?,?)",
                             (token_hash, username, pwfp, row[0] if row else now, now, ip or ""))

    def get_device(self, token_hash: str):
        """{'username','pwfp','last_seen','last_ip'} or None."""
        row = self._one("SELECT username, pwfp, last_seen, last_ip FROM devices WHERE token_hash=?", (token_hash,))
        return None if row is None else {"username": row[0], "pwfp": row[1], "last_seen": row[2], "last_ip": row[3]}

    def list_devices(self) -> list:
        """Every known device (browser that has logged in), newest first: no secrets, only the hash used as its id."""
        rows = self._all("SELECT token_hash, username, first_seen, last_seen, last_ip FROM devices ORDER BY last_seen DESC")
        return [{"id": r[0], "username": r[1], "first_seen": r[2], "last_seen": r[3], "last_ip": r[4]} for r in rows]

    def delete_device(self, token_hash: str) -> int:
        return self._write("DELETE FROM devices WHERE token_hash=?", (token_hash,))

    def session_counts(self, now=None) -> dict:
        """{user name: number of login sessions that have not expired}."""
        now = time.time() if now is None else now
        return {r[0]: r[1] for r in self._all("SELECT username, COUNT(*) FROM sessions WHERE expires>? GROUP BY username", (now,))}

    def delete_user_devices(self, username: str) -> int:
        return self._write("DELETE FROM devices WHERE username=?", (username,))

    def purge_old_devices(self, older_than: float = 400 * 86400, now=None) -> int:
        now = time.time() if now is None else now
        return self._write("DELETE FROM devices WHERE last_seen<?", (now - older_than,))

    # ---- reading progress -------------------------------------------------------
    def get_progress(self, username: str, root: str, path: str):
        row = self._one("SELECT locator, percent, updated FROM progress WHERE username=? AND root=? AND path=?",
                        (username, root, path))
        return {"locator": row[0], "percent": row[1], "updated": row[2]} if row else None

    def put_progress(self, username: str, root: str, path: str, locator: str, percent: float, now=None) -> None:
        now = time.time() if now is None else now
        self._write("INSERT OR REPLACE INTO progress VALUES (?,?,?,?,?,?)",
                    (username, root, path, locator, min(1.0, max(0.0, float(percent))), now))

    def put_progress_if_newer(self, username: str, root: str, path: str, locator: str, percent: float, when: float, now=None) -> bool:
        """The place a trusted link brings from another server, saved at `when` there: kept only when no place here is as new, so the one saved last
        wins. A time in the future (a clock that runs ahead) counts as now. False when this server's place is the newer one."""
        now = time.time() if now is None else now
        when = min(when, now)
        with self._lock, self._db:
            row = self._db.execute("SELECT updated FROM progress WHERE username=? AND root=? AND path=?", (username, root, path)).fetchone()
            if row and row[0] >= when:
                return False
            self._db.execute("INSERT OR REPLACE INTO progress VALUES (?,?,?,?,?,?)", (username, root, path, locator, min(1.0, max(0.0, float(percent))), when))
        return True

    def recent_progress(self, username: str, limit: int = 20) -> list:
        """The files this user has a saved position in, newest first, leaving out the ones they removed from the home
        page list (see dismiss_progress) unless they have been opened again since."""
        rows = self._all("SELECT p.root, p.path, p.locator, p.percent, p.updated FROM progress p "
                         "LEFT JOIN dismissed d ON d.username=p.username AND d.root=p.root AND d.path=p.path "
                         "WHERE p.username=? AND (d.at IS NULL OR p.updated > d.at) "
                         "ORDER BY p.updated DESC LIMIT ?", (username, limit))
        return [{"root": r[0], "path": r[1], "locator": r[2], "percent": r[3], "updated": r[4]} for r in rows]

    # ---- the play queue a music app saved (Subsonic savePlayQueue): ONE row per user, replaced each time, so another device can resume -------
    def playqueue_put(self, username: str, data: dict, now=None) -> None:
        self._write("INSERT OR REPLACE INTO playqueue VALUES (?,?,?)",
                    (username, json.dumps(data, separators=(",", ":")), time.time() if now is None else now))

    def playqueue_get(self, username: str):
        row = self._one("SELECT data, updated FROM playqueue WHERE username=?", (username,))
        if not row:
            return None
        try:
            return {**json.loads(row[0]), "updated": row[1]}
        except ValueError:
            return None

    def playqueue_delete(self, username: str) -> int:
        return self._write("DELETE FROM playqueue WHERE username=?", (username,))

    def dismiss_progress(self, username: str, root: str, path: str, now=None) -> None:
        """Take a file off the home page list. Its saved position is kept; it comes back when it is opened again."""
        now = time.time() if now is None else now
        self._write("INSERT OR REPLACE INTO dismissed VALUES (?,?,?,?)", (username, root, path, now))

    def progress_for(self, username: str, root: str, paths: list) -> dict:
        """{path: percent} for the given paths (used for the badges in a folder listing)."""
        out: dict = {}
        for i in range(0, len(paths), 400):
            chunk = paths[i:i + 400]
            rows = self._all("SELECT path, percent FROM progress WHERE username=? AND root=? AND path IN (%s)"
                             % ",".join("?" * len(chunk)), (username, root, *chunk))
            out.update({p: pct for p, pct in rows})
        return out

    def progress_rows(self, username: str, root: str, paths: list) -> dict:
        """{path: {'locator', 'updated'}} for the given paths (used for OPDS-PSE lastRead)."""
        out: dict = {}
        for i in range(0, len(paths), 400):
            chunk = paths[i:i + 400]
            rows = self._all("SELECT path, locator, updated FROM progress WHERE username=? AND root=? AND path IN (%s)"
                             % ",".join("?" * len(chunk)), (username, root, *chunk))
            out.update({p: {"locator": loc, "updated": upd} for p, loc, upd in rows})
        return out

    # ---- app keys: the one secret a music app uses for the Subsonic API (read-only, revocable, not the password) ------------
    def get_appkey(self, username: str):
        row = self._one("SELECT secret FROM appkeys WHERE username=?", (username,))
        return row[0] if row else None

    def set_appkey(self, username: str, secret: str, now=None) -> None:
        self._write("INSERT OR REPLACE INTO appkeys VALUES (?,?,?)", (username, secret, time.time() if now is None else now))

    def delete_appkey(self, username: str) -> int:
        return self._write("DELETE FROM appkeys WHERE username=?", (username,))

    def appkeys(self) -> dict:
        """{user name: secret}: the Subsonic login keys (few: one per user)."""
        return {r[0]: r[1] for r in self._all("SELECT username, secret FROM appkeys")}

    # ---- stored streams: encrypted logins and headers for protected streams (see vault.py); the state never sees a clear value --------------
    def stream_put(self, username: str, name: str, blob: bytes, key_id: str, now=None) -> None:
        self._write("INSERT OR REPLACE INTO streams VALUES (?,?,?,?,?)", (username, name, blob, key_id, time.time() if now is None else now))

    def stream_get(self, username: str, name: str):
        """(blob, key_id) of this user's entry, or None. Another user's entry of the same name is a different row."""
        row = self._one("SELECT blob, key_id FROM streams WHERE username=? AND name=?", (username, name))
        return (bytes(row[0]), row[1]) if row else None

    def stream_list(self, username: str) -> list:
        return [(r[0], bytes(r[1]), r[2]) for r in self._all("SELECT name, blob, key_id FROM streams WHERE username=? ORDER BY name COLLATE NOCASE", (username,))]

    def stream_delete(self, username: str, name: str) -> int:
        return self._write("DELETE FROM streams WHERE username=? AND name=?", (username, name))

    def streams_delete_user(self, username: str) -> int:
        return self._write("DELETE FROM streams WHERE username=?", (username,))

    # Every table that holds rows per user name. A name that leaves the configuration takes all of them with it, so a new
    # user who is later given the same name starts empty (purge_user). A new per-user table must be added here.
    USER_TABLES = ("sessions", "devices", "appkeys", "streams", "playqueue", "progress", "dismissed", "prefs", "shelves",
                   "bookmarks", "playlists", "kosync", "kobo_books", "kobo_sent", "kobo_state", "linkedseen", "linkedprogress", "linkedsent")

    def purge_user(self, username: str) -> int:
        """Delete everything kept for one user name: sessions and known devices, the app key, stored stream logins, the
        saved play queue, reading progress and dismissed rows, preferences, shelves, bookmarks, playlists, KOReader sync and Kobo sync. Called
        when the name disappears from the configuration (reload.py, the admin page). Returns the number of rows removed."""
        removed = 0
        with self._lock, self._db:
            self.session_epoch += 1
            for table in self.USER_TABLES:
                removed += self._db.execute("DELETE FROM %s WHERE username=?" % table, (username,)).rowcount
        if removed:
            log.info("user %r is gone from the configuration: %d stored row(s) removed", username[:40], removed)
        return removed

    def purge_appkeys(self, existing) -> int:
        """Delete the keys of users that are no longer in the configuration (a new user with the same name must not inherit one)."""
        gone = [name for name in self.appkeys() if name not in existing]
        for name in gone:
            self.delete_appkey(name)
        for (name,) in self._all("SELECT DISTINCT username FROM streams"):             # stored streams of a user that is gone: the same rule
            if name not in existing:
                self.streams_delete_user(name)
        for (name,) in self._all("SELECT username FROM playqueue"):
            if name not in existing:
                self.playqueue_delete(name)
        return len(gone)

    def appkey_users(self) -> dict:
        """{user name: when the key was made}."""
        return {r[0]: r[1] for r in self._all("SELECT username, created FROM appkeys")}

    # ---- link keys: the one read-only key of a server user (config.server_users), for another pluteus server -----------------
    # Only the SHA-256 of the key is stored (a long random key needs no slow hash), so nothing on disk can be used as a key. The
    # first characters are kept in the clear so the admin page can tell keys apart.
    LINK_KEY_SHOWN = 8
    LINK_SEEN_EVERY = 60          # "last seen" is written at most this often per key, so a busy link is not a write per request

    def make_link_key(self, username: str, now=None) -> str:
        """A new key for a server user; an earlier one stops working. The key is returned and kept nowhere."""
        key = "plk_" + secrets.token_urlsafe(32)
        self._write("INSERT OR REPLACE INTO linkkeys VALUES (?,?,?,?,NULL)",
                    (username, hashlib.sha256(key.encode("utf-8")).hexdigest(), key[:self.LINK_KEY_SHOWN], time.time() if now is None else now))
        return key

    def link_key_user(self, key: str, now=None):
        """The server user this key belongs to, or None. Notes the time of use for "last seen"."""
        row = self._one("SELECT username, last_seen FROM linkkeys WHERE key_hash=?", (hashlib.sha256(key.encode("utf-8")).hexdigest(),))
        if row is None:
            return None
        now = time.time() if now is None else now
        if row[1] is None or now - row[1] >= self.LINK_SEEN_EVERY:
            self._write("UPDATE linkkeys SET last_seen=? WHERE username=?", (now, row[0]))
        return row[0]

    def link_keys(self) -> dict:
        """{server user name: (first characters of its key, when it was made, when it was last used or None)}."""
        return {r[0]: (r[1], r[2], r[3]) for r in self._all("SELECT username, prefix, created, last_seen FROM linkkeys")}

    def revoke_link_key(self, username: str) -> int:
        """Take a server user's access away: its key, an invite not yet used (which would give a new key) and an open copy of the users."""
        self._write("DELETE FROM linkinvites WHERE username=?", (username,))
        self._write("DELETE FROM linkcopy WHERE username=?", (username,))
        return self._write("DELETE FROM linkkeys WHERE username=?", (username,))

    def purge_link_keys(self, existing) -> None:
        """Delete the keys of server users that are no longer in the configuration."""
        for name in self.link_keys():
            if name not in existing:
                self.revoke_link_key(name)

    # ---- link invites: a one-time code that another server swaps for the server user's key (linkapi.py, /link/v1/accept) -----------
    LINK_INVITE_SECONDS = 600

    def make_link_invite(self, username: str, now=None) -> str:
        """A new invite code for a server user; an earlier unused one stops working. Only its SHA-256 is kept, so the code is shown once."""
        now = time.time() if now is None else now
        code = "pli_" + secrets.token_urlsafe(24)
        self._write("INSERT OR REPLACE INTO linkinvites VALUES (?,?,?)",
                    (username, hashlib.sha256(code.encode("utf-8")).hexdigest(), now + self.LINK_INVITE_SECONDS))
        return code

    def take_link_invite(self, code: str, now=None):
        """The server user this code is an invite for, or None (wrong, used or expired). The invite is used up by it. Every pending invite
        is compared, in constant time, whether or not an earlier one matched, so the time taken says nothing about the code."""
        now = time.time() if now is None else now
        wanted = hashlib.sha256(code.encode("utf-8")).hexdigest()
        found = None
        with self._lock, self._db:
            for username, code_hash, expires in self._db.execute("SELECT username, code_hash, expires FROM linkinvites").fetchall():
                if hmac.compare_digest(code_hash, wanted):
                    found = username if expires > now else None
                    self._db.execute("DELETE FROM linkinvites WHERE username=?", (username,))
                elif expires <= now:
                    self._db.execute("DELETE FROM linkinvites WHERE username=?", (username,))
        return found

    # ---- a copy of this server's users, for the other server's one-off import (cards 97, 101A): open for a server user until a time, by hand ----
    LINK_COPY_SECONDS = 600

    def allow_link_copy(self, username: str, now=None) -> float:
        """Let the server user's key fetch this server's users (names, rights and password hashes) for LINK_COPY_SECONDS. Returns when it ends."""
        until = (time.time() if now is None else now) + self.LINK_COPY_SECONDS
        self._write("INSERT OR REPLACE INTO linkcopy VALUES (?,?)", (username, until))
        return until

    def link_copy_open(self, username: str, now=None) -> bool:
        row = self._one("SELECT expires FROM linkcopy WHERE username=?", (username,))
        return row is not None and row[0] > (time.time() if now is None else now)

    def link_copies(self, now=None) -> dict:
        """{server user name: when its copy window ends} for the windows that are open."""
        now = time.time() if now is None else now
        return {r[0]: r[1] for r in self._all("SELECT username, expires FROM linkcopy") if r[1] > now}

    # ---- linked servers: the other pluteus servers this one reads from. The key is sealed by the caller (vault.py); this only stores it ----
    def linked_put(self, name: str, address: str, blob: bytes, key_id: str, now=None) -> None:
        """Link, or link again under the same name (a new key and address). Naming the readers (linked_trust_set) starts off: it was switched on for the
        server that was there before, and the tick is given again for the one that is there now."""
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO linkedservers VALUES (?,?,?,?,?)", (name, address, blob, key_id, time.time() if now is None else now))
            self._db.execute("DELETE FROM linkedtrust WHERE name=?", (name,))
            self._db.execute("DELETE FROM linkedsent WHERE name=?", (name,))

    def linked_list(self) -> dict:
        """{name: (address, when it was linked)}."""
        return {r[0]: (r[1], r[2]) for r in self._all("SELECT name, address, created FROM linkedservers ORDER BY name COLLATE NOCASE")}

    def linked_get(self, name: str):
        """(address, sealed key, key id) or None."""
        row = self._one("SELECT address, blob, key_id FROM linkedservers WHERE name=?", (name,))
        return None if row is None else (row[0], bytes(row[1]), row[2])

    def linked_delete(self, name: str) -> int:
        with self._lock, self._db:
            self._db.execute("DELETE FROM linkedseen WHERE name=?", (name,))
            self._db.execute("DELETE FROM linkedtrust WHERE name=?", (name,))
            self._db.execute("DELETE FROM linkedprogress WHERE name=?", (name,))
            self._db.execute("DELETE FROM linkedsent WHERE name=?", (name,))
            return self._db.execute("DELETE FROM linkedservers WHERE name=?", (name,)).rowcount

    def linked_trust_set(self, name: str, trusted: bool) -> None:
        """Whether this server tells the linked server `name` who is reading (card 126A). Off until switched on; a row means on. Switching it off
        also forgets which places were sent: what is read while it is off is a place saved before the link was trusted when it is switched on again
        (linked_waiting leaves it alone; it goes over when its book is next opened, card 132A)."""
        with self._lock, self._db:
            if trusted:
                self._db.execute("INSERT OR IGNORE INTO linkedtrust VALUES (?)", (name,))
            else:
                self._db.execute("DELETE FROM linkedtrust WHERE name=?", (name,))
                self._db.execute("DELETE FROM linkedsent WHERE name=?", (name,))

    def linked_trusted(self) -> set:
        return {r[0] for r in self._all("SELECT name FROM linkedtrust")}

    EVERYONE = ":everyone"          # in linkedseen.username: a user name has no colon (config.py), so it cannot be one

    def linked_seen_set(self, name: str, usernames) -> None:
        """Who sees the linked server `name` from the home page: these users (and EVERYONE for every user). Nobody until this is called."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM linkedseen WHERE name=?", (name,))
            self._db.executemany("INSERT OR IGNORE INTO linkedseen VALUES (?,?)", [(name, u) for u in usernames])

    def linked_seen_all(self) -> dict:
        """{linked server name: set of the user names ticked for it (EVERYONE included)}."""
        seen: dict = {}
        for name, username in self._all("SELECT name, username FROM linkedseen"):
            seen.setdefault(name, set()).add(username)
        return seen

    def linked_names_for(self, username: str) -> list:
        """The linked servers this user sees, by name."""
        return [r[0] for r in self._all("SELECT DISTINCT name FROM linkedseen WHERE username IN (?, ?) ORDER BY name COLLATE NOCASE",
                                        (username, self.EVERYONE))]

    # The place in a linked server's book, kept here only. `adult` is the mark the other server gave the book's folder when it was last opened:
    # the home page makes no call, so the 18+ rule is kept from this copy. A row is made when the book is opened, so the mark is always known.
    def linked_opened(self, username: str, name: str, root: str, path: str, adult: bool, pages: int) -> None:
        self._write("INSERT INTO linkedprogress (username, name, root, path, adult, pages) VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT (username, name, root, path) DO UPDATE SET adult=excluded.adult, pages=excluded.pages",
                    (username, name, root, path, int(adult), pages))

    def linked_place(self, username: str, name: str, root: str, path: str, may_adult: bool):
        """The saved place, {} for a book that was opened but has none, None for one this user never opened or may not see."""
        row = self._one("SELECT locator, percent, updated FROM linkedprogress WHERE username=? AND name=? AND root=? AND path=? AND adult<=?",
                        (username, name, root, path, int(may_adult)))
        if row is None:
            return None
        return {"locator": row[0], "percent": row[1], "updated": row[2]} if row[0] else {}

    def linked_place_put(self, username: str, name: str, root: str, path: str, may_adult: bool, locator: str, percent: float, now=None) -> bool:
        """False when linked_place gives None: nothing is stored then."""
        return self._write("UPDATE linkedprogress SET locator=?, percent=?, updated=? WHERE username=? AND name=? AND root=? AND path=? AND adult<=?",
                           (locator, min(1.0, max(0.0, percent)), time.time() if now is None else now,
                            username, name, root, path, int(may_adult))) > 0

    # linkedsent: for a trusted link, the time of the place that was last settled with the server that owns the book (delivered, or refused for good).
    # A place saved here after that time is waiting. A book with no row here was last read before the link was trusted: it is not waiting.
    def linked_sent(self, username: str, name: str, root: str, path: str, updated: float) -> None:
        self._write("INSERT INTO linkedsent VALUES (?,?,?,?,?) ON CONFLICT (username, name, root, path) DO UPDATE SET sent=MAX(sent, excluded.sent)",
                    (username, name, root, path, updated))

    def linked_unsent(self, username: str, name: str, root: str, path: str) -> None:
        """The place saved here could not go over: it is waiting (a row that holds a time before any place)."""
        self._write("INSERT OR IGNORE INTO linkedsent VALUES (?,?,?,?,0)", (username, name, root, path))

    def linked_waiting(self, limit: int) -> list:
        """The places saved here for a server this server names its readers to, that have not gone over, oldest first. Only users who still see
        that server count."""
        rows = self._all("SELECT p.username, p.name, p.root, p.path, p.locator, p.percent, p.updated FROM linkedprogress p "
                         "JOIN linkedsent s ON s.username=p.username AND s.name=p.name AND s.root=p.root AND s.path=p.path "
                         "WHERE p.locator<>'' AND s.sent<p.updated "
                         "AND p.name IN (SELECT name FROM linkedseen WHERE username IN (p.username, ?)) ORDER BY p.updated LIMIT ?", (self.EVERYONE, limit))
        return [dict(zip(("username", "name", "root", "path", "locator", "percent", "updated"), r)) for r in rows]

    def linked_dismiss(self, username: str, name: str, root: str, path: str, now=None) -> None:
        """As dismiss_progress: off the home page list until it is read again, the place is kept."""
        self._write("UPDATE linkedprogress SET dismissed=? WHERE username=? AND name=? AND root=? AND path=?",
                    (time.time() if now is None else now, username, name, root, path))

    def linked_unfinished(self, username: str, may_adult: bool, limit: int) -> list:
        """The linked books this user left unfinished, newest first, of the servers they are ticked for now."""
        rows = self._all("SELECT name, root, path, pages, percent, updated FROM linkedprogress WHERE username=? AND adult<=? "
                         "AND locator<>'' AND percent<0.98 AND updated>dismissed "
                         "AND name IN (SELECT name FROM linkedseen WHERE username IN (?, ?)) ORDER BY updated DESC LIMIT ?",
                         (username, int(may_adult), username, self.EVERYONE, limit))
        return [dict(zip(("name", "root", "path", "pages", "percent", "updated"), r)) for r in rows]

    # ---- shelves: each user's "favourite" and "next" (read next) lists of files and folders ------------------------------------
    SHELVES = ("favourite", "next")
    MAX_SHELF = 500

    def shelf_add(self, username: str, shelf: str, root: str, path: str, is_dir: bool, now=None) -> bool:
        """Put an entry on a shelf (at the end). False when the shelf is full; adding twice changes nothing."""
        with self._lock, self._db:
            have = self._db.execute("SELECT COUNT(*), COALESCE(MAX(rank), 0) FROM shelves WHERE username=? AND shelf=?",
                                    (username, shelf)).fetchone()
            if have[0] >= self.MAX_SHELF:
                return False
            self._db.execute("INSERT OR IGNORE INTO shelves VALUES (?,?,?,?,?,?,?)",
                             (username, shelf, root, path, 1 if is_dir else 0, have[1] + 1, time.time() if now is None else now))
        return True

    def shelf_remove(self, username: str, shelf: str, root: str, path: str) -> int:
        return self._write("DELETE FROM shelves WHERE username=? AND shelf=? AND root=? AND path=?", (username, shelf, root, path))

    def shelf_list(self, username: str, shelf: str) -> list:
        """The entries of one shelf: "next" in the order the user chose, "favourite" newest first."""
        order = "rank ASC" if shelf == "next" else "added DESC"
        rows = self._all("SELECT root, path, is_dir, added FROM shelves WHERE username=? AND shelf=? ORDER BY " + order, (username, shelf))
        return [{"root": r[0], "path": r[1], "is_dir": bool(r[2]), "added": r[3]} for r in rows]

    def shelf_times(self, username: str, shelf: str, root: str, paths: list) -> dict:
        """{path: time it was put on the shelf} for those of the given paths of one library that are on that shelf."""
        out: dict = {}
        for i in range(0, len(paths), 400):
            chunk = paths[i:i + 400]
            rows = self._all("SELECT path, added FROM shelves WHERE username=? AND shelf=? AND root=? AND path IN (%s)" % ",".join("?" * len(chunk)),
                             (username, shelf, root, *chunk))
            out.update(dict(rows))
        return out

    def shelf_move(self, username: str, shelf: str, root: str, path: str, up: bool) -> bool:
        """Swap an entry of the "next" list with its neighbour above (up) or below."""
        with self._lock, self._db:
            me = self._db.execute("SELECT rank FROM shelves WHERE username=? AND shelf=? AND root=? AND path=?",
                                  (username, shelf, root, path)).fetchone()
            if me is None:
                return False
            cmp, order = ("<", "DESC") if up else (">", "ASC")
            other = self._db.execute("SELECT root, path, rank FROM shelves WHERE username=? AND shelf=? AND rank %s ? "
                                     "ORDER BY rank %s LIMIT 1" % (cmp, order), (username, shelf, me[0])).fetchone()
            if other is None:
                return False
            self._db.execute("UPDATE shelves SET rank=? WHERE username=? AND shelf=? AND root=? AND path=?",
                             (other[2], username, shelf, root, path))
            self._db.execute("UPDATE shelves SET rank=? WHERE username=? AND shelf=? AND root=? AND path=?",
                             (me[0], username, shelf, other[0], other[1]))
        return True

    def shelf_flags(self, username: str, root: str, paths: list) -> dict:
        """{path: [shelves it is on]} for the given paths of one library (the stars in a folder listing)."""
        out: dict = {}
        for i in range(0, len(paths), 400):
            chunk = paths[i:i + 400]
            rows = self._all("SELECT path, shelf FROM shelves WHERE username=? AND root=? AND path IN (%s)" % ",".join("?" * len(chunk)),
                             (username, root, *chunk))
            for p, shelf in rows:
                out.setdefault(p, []).append(shelf)
        return out

    # ---- playlists: a name and the songs in order. The songs are paths, checked by the library each time a list is shown ----------
    MAX_PLAYLISTS = 200                      # per user
    MAX_PLAYLIST_ITEMS = 2000

    @staticmethod
    def _playlist(row) -> dict:
        return {"id": row[0], "name": row[1], "comment": row[2], "items": [(root, tuple(path.split("/"))) for root, path in json.loads(row[3])],
                "created": row[4], "changed": row[5]}

    @classmethod
    def _playlist_items(cls, items) -> str:
        return json.dumps([[root, "/".join(parts)] for root, parts in items][:cls.MAX_PLAYLIST_ITEMS])      # ASCII: also holds a name that is not valid Unicode

    def playlists(self, username: str) -> list:
        """The user's playlists by name: [{"id", "name", "comment", "items": [(root, parts), ...], "created", "changed"}]."""
        rows = self._all("SELECT id, name, comment, items, created, changed FROM playlists WHERE username=? ORDER BY name COLLATE NOCASE, id", (username,))
        return [self._playlist(r) for r in rows]

    def playlist(self, username: str, ident: int):
        """One playlist of this user, or None (also for a list of somebody else)."""
        row = self._one("SELECT id, name, comment, items, created, changed FROM playlists WHERE username=? AND id=?", (username, ident))
        return self._playlist(row) if row else None

    def playlist_create(self, username: str, name: str, items, now=None):
        """The number of the new playlist, or None when the user has as many as they may have."""
        now = time.time() if now is None else now
        with self._lock, self._db:
            if self._db.execute("SELECT COUNT(*) FROM playlists WHERE username=?", (username,)).fetchone()[0] >= self.MAX_PLAYLISTS:
                return None
            return self._db.execute("INSERT INTO playlists (username, name, comment, items, created, changed) VALUES (?,?,'',?,?,?)",
                                    (username, name, self._playlist_items(items), now, now)).lastrowid

    def playlist_change(self, username: str, ident: int, fn, now=None) -> bool:
        """Read, change and write one playlist as one step, so an app and a web page that change it at once do not drop each other's change.
        `fn(playlist)` changes its "name", "comment" or "items" in place; it must be quick and must not call back into this object (the lock
        is held). What it raises leaves the list as it was. False when the user has no such list."""
        with self._lock, self._db:
            row = self._db.execute("SELECT id, name, comment, items, created, changed FROM playlists WHERE username=? AND id=?", (username, ident)).fetchone()
            if row is None:
                return False
            playlist = self._playlist(row)
            fn(playlist)
            self._db.execute("UPDATE playlists SET name=?, comment=?, items=?, changed=? WHERE id=?",
                             (playlist["name"], playlist["comment"], self._playlist_items(playlist["items"]), time.time() if now is None else now, ident))
        return True

    def playlist_delete(self, username: str, ident: int) -> bool:
        return self._write("DELETE FROM playlists WHERE username=? AND id=?", (username, ident)) > 0

    # ---- bookmarks in audio and video files -------------------------------------------------------------------------------------
    MAX_BOOKMARKS = 200

    def add_bookmark(self, username: str, root: str, path: str, position: float, note: str, now=None):
        """The new bookmark's id, or None when this file already has the maximum for this user."""
        with self._lock, self._db:
            have = self._db.execute("SELECT COUNT(*) FROM bookmarks WHERE username=? AND root=? AND path=?", (username, root, path)).fetchone()[0]
            if have >= self.MAX_BOOKMARKS:
                return None
            cur = self._db.execute("INSERT INTO bookmarks (username, root, path, position, note, created) VALUES (?,?,?,?,?,?)",
                                   (username, root, path, position, note, time.time() if now is None else now))
            return cur.lastrowid

    def list_bookmarks(self, username: str, root: str, path: str) -> list:
        rows = self._all("SELECT id, position, note, created FROM bookmarks WHERE username=? AND root=? AND path=? ORDER BY position",
                         (username, root, path))
        return [{"id": r[0], "position": r[1], "note": r[2], "created": r[3]} for r in rows]

    def delete_bookmark(self, username: str, bookmark_id: int) -> int:
        return self._write("DELETE FROM bookmarks WHERE id=? AND username=?", (bookmark_id, username))

    # ---- KOReader progress sync ---------------------------------------------------------------------------------------------
    def put_kosync(self, username: str, document: str, progress: str, percentage: float, device: str, device_id: str, now=None) -> None:
        self._write("INSERT OR REPLACE INTO kosync VALUES (?,?,?,?,?,?,?)",
                    (username, document, progress, percentage, device, device_id, time.time() if now is None else now))

    def get_kosync(self, username: str, document: str):
        row = self._one("SELECT progress, percentage, device, device_id, timestamp FROM kosync WHERE username=? AND document=?",
                        (username, document))
        return None if row is None else {"progress": row[0], "percentage": row[1], "device": row[2], "device_id": row[3],
                                         "timestamp": int(row[4])}

    # ---- Kobo sync (kobo.py): which file a book id is, which books the Kobo has, and the reading state it sent ---------------------
    def kobo_remember(self, username: str, books: list) -> None:
        """[(book id, root, path)]: the ids handed to a Kobo, so its later requests (download, cover, state) can be answered."""
        if books:
            with self._lock, self._db:
                self._db.executemany("INSERT OR REPLACE INTO kobo_books VALUES (?,?,?,?)", [(username, *b) for b in books])

    def kobo_where(self, username: str, book: str):
        """(root, path) of a book id this user has been sent, or None."""
        row = self._one("SELECT root, path FROM kobo_books WHERE username=? AND book=?", (username, book))
        return (row[0], row[1]) if row else None

    def kobo_sent(self, username: str) -> dict:
        """{book id: None while it is on the Kobo, else the time it was removed there}."""
        return {r[0]: r[1] for r in self._all("SELECT book, removed FROM kobo_sent WHERE username=?", (username,))}

    def kobo_mark_sent(self, username: str, books: list, now=None) -> None:
        now = time.time() if now is None else now
        if books:
            with self._lock, self._db:
                self._db.executemany("INSERT OR REPLACE INTO kobo_sent VALUES (?,?,?,NULL)", [(username, b, now) for b in books])

    def kobo_removed(self, username: str, book: str, now=None) -> int:
        """The Kobo removed this book: it is not sent again until it is put on the list again."""
        return self._write("UPDATE kobo_sent SET removed=? WHERE username=? AND book=?", (time.time() if now is None else now, username, book))

    def kobo_unsend(self, username: str, book: str) -> int:
        return self._write("DELETE FROM kobo_sent WHERE username=? AND book=?", (username, book))

    def kobo_forget(self, username: str) -> int:
        """A Kobo starting afresh (no sync token): everything is sent again."""
        return self._write("DELETE FROM kobo_sent WHERE username=?", (username,))

    def kobo_state(self, username: str, book: str):
        row = self._one("SELECT data FROM kobo_state WHERE username=? AND book=?", (username, book))
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def kobo_put_state(self, username: str, book: str, data: dict, now=None) -> None:
        self._write("INSERT OR REPLACE INTO kobo_state VALUES (?,?,?,?)",
                    (username, book, json.dumps(data, separators=(",", ":")), time.time() if now is None else now))

    def kobo_states_since(self, username: str, since: float) -> list:
        """[(book id, state)] changed after `since`."""
        out = []
        for book, data in self._all("SELECT book, data FROM kobo_state WHERE username=? AND updated>?", (username, since)):
            try:
                out.append((book, json.loads(data)))
            except ValueError:
                continue
        return out

    # ---- preferences ------------------------------------------------------------
    def get_prefs(self, username: str) -> dict:
        row = self._one("SELECT data FROM prefs WHERE username=?", (username,))
        try:
            return json.loads(row[0]) if row else {}
        except ValueError:
            return {}

    def set_prefs(self, username: str, data: dict) -> None:
        self._write("INSERT OR REPLACE INTO prefs VALUES (?,?)", (username, json.dumps(data, ensure_ascii=False)))

    def update_prefs(self, username: str, fn) -> dict:
        """Read, change and write one user's preferences as ONE step under the state lock, so two requests at once (two
        tabs: a theme change and a view switch) cannot drop each other's change. `fn(prefs)` gets the stored dict and
        returns the dict to store; a function that changes it in place and returns nothing is fine too. It must be quick
        and must not call back into this object (the lock is held). Returns what was stored."""
        with self._lock, self._db:
            row = self._db.execute("SELECT data FROM prefs WHERE username=?", (username,)).fetchone()
            try:
                prefs = json.loads(row[0]) if row else {}
            except ValueError:
                prefs = {}
            if not isinstance(prefs, dict):
                prefs = {}
            changed = fn(prefs)
            if changed is None:
                changed = prefs
            self._db.execute("INSERT OR REPLACE INTO prefs VALUES (?,?)", (username, json.dumps(changed, ensure_ascii=False)))
            return changed

    # ---- backups ----------------------------------------------------------------
    @staticmethod
    def _is_backup(name: str) -> bool:
        return name.startswith("state-") and name.endswith(".sqlite3")

    def _copy_to(self, target: str) -> None:
        """Copy the database into the file `target` with SQLite's online backup API, from a connection of its own: the
        shared connection and its lock are not held, so requests keep reading and writing while the copy runs (WAL)."""
        src = sqlite3.connect(self.path, timeout=30)
        try:
            dst = sqlite3.connect(target)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()

    def backup(self, directory: str, keep: int = 7, now=None):
        """Dated copy of the state file made with SQLite's online backup API; older ones pruned. The copy is written under a
        .tmp name and renamed when it is complete, so a copy that failed midway never counts as a backup."""
        if not self.persistent:
            return None
        os.makedirs(directory, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
        target = os.path.join(directory, "state-%s.sqlite3" % stamp)
        partial = target + ".tmp"
        for name in os.listdir(directory):                    # left by a server that was killed mid-backup
            if name.startswith("state-") and name.endswith(".tmp"):
                self._remove(os.path.join(directory, name))
        try:
            self._copy_to(partial)
            os.replace(partial, target)
        except BaseException:
            self._remove(partial)
            raise
        old = sorted(n for n in os.listdir(directory) if self._is_backup(n))
        for name in old[:-keep] if keep > 0 else old:
            self._remove(os.path.join(directory, name))
        return target

    @staticmethod
    def _remove(path: str) -> None:
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass

    def housekeeping(self, backup_dir: str, now=None, every: float = 20 * 3600) -> None:
        """Purge expired sessions and, when the newest backup is older than `every` seconds, make a new one."""
        now = time.time() if now is None else now
        self.purge_expired(now)
        self.purge_old_devices(now=now)
        if not self.persistent:
            return
        try:
            names = sorted(n for n in os.listdir(backup_dir) if self._is_backup(n)) if os.path.isdir(backup_dir) else []
            newest = os.path.getmtime(os.path.join(backup_dir, names[-1])) if names else 0
        except OSError:
            newest = 0
        if now - newest > every:
            try:
                self.backup(backup_dir, now=now)
            except (OSError, sqlite3.Error) as e:
                log.warning("state backup failed: %s", e)

    def close(self) -> None:
        with self._lock:
            self._db.close()
