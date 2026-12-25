"""What the admin app does, without any window: read a config.toml, change users, edit the file as text.

All of it sits on top of useredit, so the same rules apply as on the command line: every change is re-parsed and
validated before anything is written, comments are kept, the old file is kept as config.toml.bak and the file is
replaced atomically. A running server notices user changes within a few seconds; other settings need a restart.
"""
from __future__ import annotations

import json
import os

from . import libedit, useredit
from .auth import MIN_PASSWORD, hash_password
from .config import Config
from .useredit import EditError

MEMORY_FILE = os.path.join(os.path.expanduser("~"), ".pluteus-admin.json")


def remembered_config() -> str:
    """The config file used last time ('' when there is none, or it is gone)."""
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            path = json.load(f).get("config", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return path if isinstance(path, str) and os.path.isfile(path) else ""


def remember_config(path: str) -> None:
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump({"config": path}, f)
    except OSError:
        pass                                   # a convenience only


class AdminModel:
    def __init__(self, path: str):
        self.path = path
        self.loaded_text = ""
        self.reload()

    # ---- reading ----------------------------------------------------------------------------------------------
    def reload(self) -> Config:
        """Read the file again (and remember its text, to notice if someone else changes it meanwhile)."""
        self.loaded_text = useredit.read_config_text(self.path)
        return useredit.validate(self.loaded_text)

    def config(self) -> Config:
        return useredit.validate(useredit.read_config_text(self.path))

    def users(self) -> list:
        return list(self.config().users.values())

    def server_users(self) -> dict:
        return dict(self.config().server_users)

    def root_names(self) -> list:
        return list(self.config().roots)

    # ---- libraries ----------------------------------------------------------------------------------------------
    def libraries(self) -> list:
        return list(self.config().roots.values())

    def add_library(self, name: str, folder: str, bases: tuple = ()) -> Config:
        """bases: the server's library_bases; a typed folder must then be inside one of them (libedit.check_folder)."""
        return libedit.add_root(self.path, name, folder, tuple(bases))

    def set_subsonic(self, shown, uploads: bool) -> Config:
        return libedit.set_subsonic(self.path, shown, uploads)

    def remove_library(self, name: str) -> Config:
        with useredit.EDIT_LOCK:                  # the count and the removal are one step
            if len(self.config().roots) <= 1:
                raise EditError("the last library cannot be removed (there must be at least one)")
            return libedit.remove_root(self.path, name)

    # ---- users --------------------------------------------------------------------------------------------------
    @staticmethod
    def _check_password(password: str, again: str) -> None:
        if password != again:
            raise EditError("the two passwords differ")
        if len(password) < MIN_PASSWORD:
            raise EditError("the password must be at least %d characters" % MIN_PASSWORD)

    # Each change returns the Config as saved, so a running server can put the new users in force at once (adminapp.py).
    def add_user(self, name: str, password: str, again: str, roots=(), adult: bool = False, upload: bool = True,
                 admin: bool = False, notes: bool = False) -> Config:
        name = name.strip()
        if not name:
            raise EditError("the user needs a name")
        self._check_password(password, again)
        return useredit.add_user(self.path, name, hash_password(password), tuple(roots), adult, upload, admin, notes)

    def import_user(self, name: str, password_hash: str, roots=(), adult: bool = False, upload: bool = True, notes: bool = False) -> Config:
        """A user copied from a linked server, with the password hash it has there (card 101A). Never an admin (103B)."""
        return useredit.add_user(self.path, name, password_hash, tuple(roots), adult, upload, False, notes)

    def change_password(self, name: str, password: str, again: str) -> Config:
        self._check_password(password, again)
        return useredit.set_user(self.path, name, password_hash=hash_password(password))

    def set_access(self, name: str, roots=(), adult: bool = False, upload: bool = True, admin: bool = False, notes=None) -> Config:
        """roots: root names, or ("*",) for every root; empty = none. notes: None leaves the right as it is."""
        return useredit.set_user(self.path, name, roots=tuple(roots), adult=adult, upload=upload, admin=admin, notes=notes)

    def remove_user(self, name: str) -> Config:
        with useredit.EDIT_LOCK:                  # the count and the removal are one step
            if len(self.config().users) <= 1:
                raise EditError("the last user cannot be removed (nobody could log in afterwards)")
            return useredit.remove_user(self.path, name)

    # ---- server users: other pluteus servers that read from this one (only the "trusted" mark of an existing one is edited here; its rights are edited in the file) ----------
    def add_server_user(self, name: str, roots=(), adult: bool = False, video: bool = False, trusted: bool = False) -> Config:
        name = name.strip()
        if not name:
            raise EditError("the server user needs a name")
        return useredit.add_server_user(self.path, name, tuple(roots), adult, video, trusted)

    def set_server_user_trusted(self, name: str, trusted: bool) -> Config:
        return useredit.set_server_user_trusted(self.path, name, trusted)

    def remove_server_user(self, name: str) -> Config:
        return useredit.remove_server_user(self.path, name)

    # ---- the file as text -----------------------------------------------------------------------------------------
    def read_text(self) -> str:
        self.loaded_text = useredit.read_config_text(self.path)
        return self.loaded_text

    def changed_on_disk(self) -> bool:
        """True when the file is no longer what read_text()/reload() last showed (another admin, or a hand edit)."""
        try:
            return useredit.read_config_text(self.path) != self.loaded_text
        except EditError:
            return True

    def check_text(self, text: str) -> Config:
        """Raises EditError with a readable message when the text would not be a valid config (the overlap checks of
        load_config included: the config file inside a library or inside uploads_dir)."""
        return useredit.validate(text, self.path)

    def save_text(self, text: str) -> Config:
        """Validate, keep the old file as .bak, replace the file. Nothing is written when validation fails."""
        text = text.replace("\r\n", "\n") if "\r\n" not in self.loaded_text else text.replace("\r\n", "\n").replace("\n", "\r\n")
        with useredit.EDIT_LOCK:
            cfg = useredit.validate(text, self.path)
            useredit._save(self.path, text)
        self.loaded_text = text
        return cfg
