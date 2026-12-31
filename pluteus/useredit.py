"""Add, change and remove [[users]] (and add and remove [[server_users]]) in config.toml without touching anything else in the file.

Text-level editing on purpose: a TOML writer would throw away the comments. Every edit is
re-parsed and validated (and checked to have done what was asked) BEFORE anything is written;
the file is then replaced atomically and the previous version kept as config.toml.bak.
Comments sitting above a removed [[users]] header are left in place.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import tomllib
from dataclasses import replace

from .config import ConfigError, Config, ServerUser, User, check_config_paths, parse_config, resolve_relative_paths


class EditError(Exception):
    """The edit was refused; nothing was written."""


# Every editor of the config file in this process (users, libraries, the admin text save) holds this from its read to its
# save, so two admin POSTs at once cannot drop each other's change. Re-entrant: an editor may call another one.
EDIT_LOCK = threading.RLock()


_TABLE = re.compile(r"^\s*(\[\[?)\s*([A-Za-z0-9_.\"' -]+?)\s*\]\]?\s*(#.*)?$")
_NAME_LINE = re.compile(r"""^\s*name\s*=\s*(?:"((?:[^"\\]|\\.)*)"|'([^']*)')\s*(?:#.*)?$""")
UNSET = object()


def _q(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _roots_line(roots) -> str:
    return "roots = [%s]" % ", ".join(_q(r) for r in roots)


def _parse(text: str):
    nl = "\r\n" if "\r\n" in text else "\n"
    return text.splitlines(), nl, text.endswith(("\n", "\r"))


def _join(lines: list, nl: str, trailing: bool) -> str:
    return nl.join(lines) + (nl if trailing and lines else "")


def _user_blocks(lines: list, table: str = "users") -> list:
    """The [[<table>]] blocks: [[users]] by default, [[server_users]] when asked."""
    heads = []
    for i, line in enumerate(lines):
        m = _TABLE.match(line)
        if m:
            heads.append((i, m.group(1) == "[[" and m.group(2).strip() == table))
    blocks = []
    for k, (start, is_wanted) in enumerate(heads):
        if not is_wanted:
            continue
        end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        name = None
        for j in range(start + 1, end):
            m = _NAME_LINE.match(lines[j])
            if m:
                try:
                    name = json.loads('"%s"' % m.group(1)) if m.group(1) is not None else m.group(2)
                except ValueError:
                    name = m.group(1)
                break
        blocks.append({"start": start, "end": end, "name": name})
    return blocks


def _find(lines: list, name: str, table: str = "users") -> dict:
    for b in _user_blocks(lines, table):
        if b["name"] == name:
            return b
    raise EditError("no %s named %r" % ("server user" if table == "server_users" else "user", name))


def _value_end(body: list, i: int) -> int:
    """Index of the last line of the value that starts on body[i] (arrays may span lines)."""
    depth, j, first = 0, i, True
    while j < len(body):
        s = body[j]
        if first:
            s, first = s.split("=", 1)[1], False
        quote, k = None, 0
        while k < len(s):
            c = s[k]
            if quote:
                if c == "\\" and quote == '"':
                    k += 1
                elif c == quote:
                    quote = None
            elif c in "\"'":
                quote = c
            elif c == "#":
                break
            elif c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
            k += 1
        if depth <= 0:
            return j
        j += 1
    return len(body) - 1


def _set_key(body: list, key: str, new_line) -> list:
    """Replace, insert or (new_line None) delete one key inside a [[users]] block body."""
    pattern = re.compile(r"^\s*%s\s*=" % re.escape(key))
    for i, line in enumerate(body):
        if pattern.match(line):
            end = _value_end(body, i)
            return body[:i] + ([new_line] if new_line is not None else []) + body[end + 1:]
    if new_line is None:
        return body
    last = max((i for i, line in enumerate(body) if line.strip() and not line.lstrip().startswith("#")),
               default=-1)
    return body[:last + 1] + [new_line] + body[last + 1:]


# ---- text -> text operations ---------------------------------------------------
def add_user_text(text: str, name: str, password_hash: str, roots=(), adult: bool = False, upload: bool = True,
                  admin: bool = False, notes: bool = False, child: bool = False) -> str:
    lines, nl, trailing = _parse(text)
    if any(b["name"] == name for b in _user_blocks(lines)):
        raise EditError("user %r already exists" % name)
    block = ["[[users]]", "name = %s" % _q(name), "password_hash = %s" % _q(password_hash)]
    if roots:
        block.append(_roots_line(roots))
    if adult:
        block.append("adult = true")
    if not upload:
        block.append("upload = false")
    if admin:
        block.append("admin = true")
    if notes:
        block.append("notes = true")
    if child:
        block.append("child = true")
    return _append_block(lines, nl, block)


def _append_block(lines: list, nl: str, block: list) -> str:
    while lines and not lines[-1].strip():
        lines.pop()
    return _join(lines + ([""] if lines else []) + block, nl, True)


def add_server_user_text(text: str, name: str, roots=(), adult: bool = False, video: bool = False, trusted: bool = False) -> str:
    lines, nl, _ = _parse(text)
    if any(b["name"] == name for b in _user_blocks(lines, "server_users")):
        raise EditError("server user %r already exists" % name)
    block = ["[[server_users]]", "name = %s" % _q(name)]
    if roots:
        block.append(_roots_line(roots))
    if adult:
        block.append("adult = true")
    if video:
        block.append("video = true")
    if trusted:
        block.append("trusted = true")
    return _append_block(lines, nl, block)


def set_server_user_trusted_text(text: str, name: str, trusted: bool) -> str:
    lines, nl, trailing = _parse(text)
    b = _find(lines, name, "server_users")
    body = _set_key(lines[b["start"] + 1:b["end"]], "trusted", "trusted = true" if trusted else None)       # off by default, so only "on" is written
    return _join(lines[:b["start"] + 1] + body + lines[b["end"]:], nl, trailing)


def set_user_text(text: str, name: str, *, password_hash=None, roots=UNSET, adult=None, upload=None, admin=None, notes=None, child=None) -> str:
    lines, nl, trailing = _parse(text)
    b = _find(lines, name)
    body = lines[b["start"] + 1:b["end"]]
    if password_hash is not None:
        body = _set_key(body, "password_hash", "password_hash = %s" % _q(password_hash))
    if roots is not UNSET:
        body = _set_key(body, "roots", _roots_line(roots) if roots else None)
    if adult is not None:
        body = _set_key(body, "adult", "adult = true" if adult else None)
    if upload is not None:                      # uploads are on by default, so only "off" is written
        body = _set_key(body, "upload", None if upload else "upload = false")
    if admin is not None:                       # off by default, so only "on" is written
        body = _set_key(body, "admin", "admin = true" if admin else None)
    if notes is not None:                       # off by default, so only "on" is written
        body = _set_key(body, "notes", "notes = true" if notes else None)
    if child is not None:                       # off by default, so only "on" is written
        body = _set_key(body, "child", "child = true" if child else None)
    return _join(lines[:b["start"] + 1] + body + lines[b["end"]:], nl, trailing)


def _is_filler(line: str) -> bool:
    return not line.strip() or line.lstrip().startswith("#")


def _cut_block(lines: list, start: int, end: int) -> None:
    """Remove the table lines[start:end] in place (used for [[users]] and [[roots]] alike). A table runs to the next header,
    so its last lines are often the blank line and the comments that belong to the NEXT table: those stay. The blank
    lines above the removed table go with it."""
    while end > start + 1 and _is_filler(lines[end - 1]):
        end -= 1
    while start > 0 and not lines[start - 1].strip():
        start -= 1
    del lines[start:end]


def remove_user_text(text: str, name: str, table: str = "users") -> str:
    lines, nl, trailing = _parse(text)
    b = _find(lines, name, table)
    _cut_block(lines, b["start"], b["end"])
    return _join(lines, nl, trailing)


# ---- validation and saving -----------------------------------------------------
def validate(text: str, path: str | None = None) -> Config:
    """The Config this text would give, or EditError. With `path` (where the text is, or will be, saved) the overlap checks
    of load_config run too: the config file inside a library or inside uploads_dir is refused before anything is written."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise EditError("the edit would produce invalid TOML (%s); nothing written" % e)
    try:
        if path:
            data = resolve_relative_paths(data, path)      # the same reading as load_config, so the checks match the next start
        cfg = parse_config(data, check_roots=False)
        if path:
            check_config_paths(cfg, path)
        return cfg
    except ConfigError as e:
        raise EditError("%s; nothing written" % e)


def read_config_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:      # tolerate a BOM; saving writes none
            return f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise EditError("cannot read %s: %s" % (path, e))


def _save(path: str, text: str) -> None:
    # copyfile, not copy2: the backup needs the content only, and copying timestamps fails (EPERM) for a
    # non-root user on some bind mounts (found with Docker Desktop on Windows).
    shutil.copyfile(path, path + ".bak")
    try:
        shutil.copymode(path, path + ".bak")    # the backup holds the password hashes too: never more readable than the config
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())                # on disk before the replace: a power cut must not leave an empty config
        try:
            shutil.copymode(path, tmp)      # mkstemp makes the file owner-only; keep the original's permissions
        except OSError:
            pass
        for attempt in range(8):            # Windows refuses to replace a file another process has open for a moment
            try:                            # (virus scanner, backup tool, the running server's reload poll)
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.15)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def apply_edit(path: str, new_text: str, check) -> Config:
    """Validate new_text (the overlap checks included), confirm check(cfg) holds (the edit really did what was asked), then
    save. The caller holds EDIT_LOCK from its read of the file to this save."""
    with EDIT_LOCK:
        cfg = validate(new_text, path)
        if not check(cfg):
            raise EditError("internal check failed: the edit did not produce the expected user; nothing written")
        _save(path, new_text)
        return cfg


def add_user(path: str, name: str, password_hash: str, roots=(), adult: bool = False, upload: bool = True,
             admin: bool = False, notes: bool = False, child: bool = False) -> Config:
    with EDIT_LOCK:
        new = add_user_text(read_config_text(path), name, password_hash, tuple(roots), adult, upload, admin, notes, child)
        return apply_edit(path, new, lambda c: c.users.get(name) == User(name, password_hash, tuple(roots), adult, upload, admin, notes=notes, child=child))


def import_users(path: str, rows: list) -> tuple:
    """Add users copied from a linked server (linkimport.plan's rows), never as an administrator (card 103B): (the new Config, or None when none
    was added; [(name, why not)]). One save for all of them, so config.toml.bak is the file from before the import."""
    with EDIT_LOCK:
        text, cfg, failed = read_config_text(path), None, []
        for r in rows:
            user = User(r["name"], r["password_hash"], tuple(r["roots"]), r["adult"], r["upload"], notes=r["notes"], child=r["child"])
            try:
                new = add_user_text(text, user.name, user.password_hash, user.roots, user.adult, user.upload, False, user.notes, user.child)
                got = validate(new, path)
                if got.users.get(user.name) != user:
                    raise EditError("internal check failed: the edit did not produce the expected user")
            except EditError as e:
                failed.append((user.name, str(e)))
            else:
                text, cfg = new, got
        if cfg is not None:
            _save(path, text)
        return cfg, failed


def set_user(path: str, name: str, *, password_hash=None, roots=UNSET, adult=None, upload=None, admin=None, notes=None, child=None) -> Config:
    with EDIT_LOCK:
        text = read_config_text(path)
        before = validate(text).users.get(name)
        if before is None:
            raise EditError("no user named %r" % name)
        want_roots = before.roots if roots is UNSET else tuple(roots or ())
        want_adult = before.adult if adult is None else adult
        want_upload = before.upload if upload is None else upload
        want_admin = before.admin if admin is None else admin
        want_notes = before.notes if notes is None else notes
        want_child = before.child if child is None else child
        want_hash = before.password_hash if password_hash is None else password_hash
        new = set_user_text(text, name, password_hash=password_hash, roots=roots, adult=adult, upload=upload, admin=admin, notes=notes, child=child)
        return apply_edit(path, new, lambda c: name in c.users and c.users[name].roots == want_roots
                          and c.users[name].adult == want_adult and c.users[name].upload == want_upload
                          and c.users[name].admin == want_admin and c.users[name].notes == want_notes and c.users[name].child == want_child
                          and c.users[name].password_hash == want_hash)


def remove_user(path: str, name: str) -> Config:
    with EDIT_LOCK:
        new = remove_user_text(read_config_text(path), name)
        return apply_edit(path, new, lambda c: name not in c.users)


def add_server_user(path: str, name: str, roots=(), adult: bool = False, video: bool = False, trusted: bool = False) -> Config:
    with EDIT_LOCK:
        new = add_server_user_text(read_config_text(path), name, tuple(roots), adult, video, trusted)
        return apply_edit(path, new, lambda c: c.server_users.get(name) == ServerUser(name, tuple(roots), adult, video, trusted))


def set_server_user_trusted(path: str, name: str, trusted: bool) -> Config:
    with EDIT_LOCK:
        text = read_config_text(path)
        before = validate(text).server_users.get(name)
        if before is None:
            raise EditError("no server user named %r" % name)
        new = set_server_user_trusted_text(text, name, trusted)
        return apply_edit(path, new, lambda c: c.server_users.get(name) == replace(before, trusted=trusted))


def remove_server_user(path: str, name: str) -> Config:
    with EDIT_LOCK:
        new = remove_user_text(read_config_text(path), name, "server_users")
        return apply_edit(path, new, lambda c: name not in c.server_users)
