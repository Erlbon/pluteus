"""Server configuration, loaded from a TOML file (see config.example.toml)."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field

DEFAULT_EXCLUDES = ("$recycle.bin", "system volume information", "@eadir", "lost+found",
                    "thumbs.db", "desktop.ini")
DEFAULT_EXTENSIONS = (".epub", ".cbz", ".cbr", ".cb7", ".cbt", ".pdf")
# Leading lineage/DDC number, either "3.23 - " or "0. ": hidden in the display name only.
DEFAULT_DISPLAY_STRIP = r"^\d+(?:\.\d+)*(?: - |\.\s+)"

MIME_TYPES = {
    ".epub": "application/epub+zip",
    ".cbz": "application/vnd.comicbook+zip",
    ".cbr": "application/vnd.comicbook-rar",
    ".cb7": "application/x-cb7",
    ".cbt": "application/x-cbt",
    ".pdf": "application/pdf",
}

_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class ConfigError(Exception):
    pass


ALL_ROOTS = "*"      # in a user's roots list: every root, including ones added later


@dataclass(frozen=True)
class Root:
    name: str
    path: str
    notes: str = ""        # "edit": users with the notes right may write a folder's note file (artist.md ...) into this library, for everyone
    subsonic: bool = True  # music apps (the Subsonic API) see this library; false = left out of it (set on the admin page's Libraries tab)
    artist_level: int = 1  # for music apps: how many folders down the artists are (1 = the top folders; 2 = Letter/Artist; 3 = Genre/Letter/Artist)


@dataclass(frozen=True)
class User:
    name: str
    password_hash: str
    roots: tuple = ()      # the roots this user may open; ("*",) = every root; empty = none (a new user starts with none)
    adult: bool = False    # may see folders carrying the adult marker file
    upload: bool = True    # may use the personal upload folder (when uploads_dir is set)
    admin: bool = False    # may sign in to the admin page (admin_port); never given by default
    read_only: bool = False  # set only on a login made with the user's app key: reading and listing, nothing else (see auth.py)
    notes: bool = False    # may write shared notes into the libraries that allow it (notes = "edit" on the root)
    child: bool = False    # a random mix takes from the folders with the kids marker too, and never from adult folders (mix.py)

    def may_use(self, root_name: str) -> bool:
        return ALL_ROOTS in self.roots or root_name in self.roots


@dataclass(frozen=True)
class ServerUser:
    """Another pluteus server that may read this one through /link/v1 (linkapi.py). It has a key and nothing else: no password, no upload folder,
    no notes and no admin page, and only the libraries named here."""
    name: str
    roots: tuple = ()      # the libraries it may open; ("*",) = every library; empty = none
    adult: bool = False    # may be sent folders carrying the adult marker file (they are marked as adult in what is sent)
    video: bool = False    # may be sent video files: off unless switched on, a film does not suit a link
    trusted: bool = False  # one of the owner's own servers: it may say which of this server's users is reading (card 126A)

    def as_user(self, reader: User | None = None) -> User:
        """Who a request on this link acts as: the link's own guest, or (a trusted link that names a reader) that reader. A reader is limited
        by the link as well: the libraries both allow, the adult right only when both have it. Never admin, upload or notes, and read only,
        so an administrator reads as an ordinary user (card 128A) and a `.private` folder is open only to a reader it names."""
        if reader is None:
            return User(self.name, "", self.roots, self.adult, upload=False, admin=False, read_only=True, notes=False)
        if ALL_ROOTS in self.roots:
            roots = reader.roots
        elif ALL_ROOTS in reader.roots:
            roots = self.roots
        else:
            roots = tuple(r for r in self.roots if r in reader.roots)
        return User(reader.name, "", roots, self.adult and reader.adult, upload=False, admin=False, read_only=True, notes=False)


@dataclass(frozen=True)
class CastDevice:
    """A TV or Chromecast on the network that Pluteus can play files on (castdevices.py). Listed by address: discovery by multicast does not
    pass through Docker Desktop on Windows."""
    name: str              # what the page shows; also the device's id
    address: str           # its IP address (or host name)
    kind: str = "cast"     # how it is controlled: "cast" = Google Cast (Chromecast, Google TV)
    users: tuple = ()      # the users who may cast to it; empty = every signed-in user


@dataclass(frozen=True)
class Config:
    roots: dict
    users: dict
    host: str = "127.0.0.1"
    port: int = 8080
    page_size: int = 50
    base_path: str = ""
    display_strip: str = DEFAULT_DISPLAY_STRIP
    extensions: tuple = DEFAULT_EXTENSIONS
    excludes: frozenset = frozenset(DEFAULT_EXCLUDES)
    adult_marker: str = ".adult"
    private_marker: str = ".private"   # folder (and below) only for administrators, plus any users named inside the file
    hidden_marker: str = ".hidden"     # folder left out of listings and feeds (a direct link still works)
    kids_marker: str = ".kids"         # folder (and below) left out of a random mix, except for users marked as a child
    realm: str = "pluteus"
    auth_cache_seconds: int = 300
    anonymous_user: str = ""   # requests with NO credentials act as this user (off by default)
    metadata: bool = True      # read title/author/series from inside EPUBs
    cache_dir: str = ""        # folder for the SQLite metadata cache; "" = data_dir, else in memory only
    data_dir: str = ""         # folder for state.sqlite3 (sessions, reading progress); "" = in memory only
    themes_dir: str = ""       # folder holding user themes (themes_dir/<name>/theme.css)
    theme: str = "default"     # theme used until a user picks another
    session_days: int = 30     # login sessions last this long, renewed while in use
    cookie_secure: str = "auto"   # "auto": Secure cookie when the request is HTTPS; or "always" / "never"
    trust_proxy: bool = False  # believe X-Forwarded-For / X-Forwarded-Proto (only behind your own proxy)
    allowed_hosts: tuple = ()  # extra host names a browser may use (CSRF check), e.g. when a proxy rewrites Host
    opds_pse: bool = True      # OPDS-PSE page streaming links for comics (reads each CBZ's page list once)
    show_all_files: bool = True    # list and open every file; False = only the types in `extensions` (book server)
    text_view_kb: int = 1024       # the text viewer shows at most this much of a file (the rest is a download)
    admin_port: int = 0            # the admin page listens here (0 = off). NEVER route or forward this port to the internet
    admin_host: str = "127.0.0.1"  # the address it listens on ("0.0.0.0" inside Docker, then publish the port on the LAN only)
    library_bases: tuple = ()      # the admin page's folder picker lists folders only below these (empty: anywhere, but only for a browser on this same computer)
    admin_url: str = ""            # where the admin page is, for the Admin link administrators see even behind a proxy (e.g. http://pluteus.lan:8101/)
    join_token: str = ""           # set only by `pluteus share --private`: /join/<token> signs a visitor in as join_user
    join_user: str = ""
    share_target: bool = True      # the installed app appears in the Android Share menu (needs uploads_dir); false = leave it out of the manifest
    webdav: bool = False           # read-only WebDAV under /dav (mount the library in Explorer, Finder, file managers)
    thumbnails: bool = False       # cover thumbnails (/thumb): in the OPDS feeds and the web cover view. Off until switched on
    kosync: bool = False           # KOReader progress sync under /kosync
    kobo: bool = False             # Kobo sync under /kobo/<app key>: a Kobo's own reader gets the user's Read next list
    subsonic: bool = False       # answer the Subsonic / OpenSubsonic API under /rest (music apps, Android Auto through them)
    subsonic_uploads: bool = True  # music apps see each user's upload folder too; false = left out (admin page, Libraries tab)
    relay: bool = False            # the stream relay under /relay: radio stations a browser cannot play directly (plain http on an https site, no CORS) go through the server
    relay_streams_user: int = 2    # most streams one user may have open through the relay at once
    relay_streams_total: int = 6   # most streams open through the relay at once, all users together
    debug: bool = False            # debug logging ALWAYS on (see debuglog.py); off by default. The admin page can also switch it on for 15 minutes
    relay_allow: tuple = ()        # hosts pluteus may fetch even on a private address or an unusual port, as "host:port" (a media server on the same machine)
    relay_key: str = ""            # the key that encrypts stored logins and headers for protected streams; "" = pluteus makes one in the data folder (relay.key)
    cast: bool = False             # play files on TVs and Chromecasts on the network (cast.py, castdevices.py); the devices are listed in [[cast_devices]]
    cast_devices: tuple = ()       # the CastDevice entries of [[cast_devices]]
    server_users: dict = field(default_factory=dict)   # name -> ServerUser, from [[server_users]]: other pluteus servers that may read this one. Kept apart from `users` so none of them can ever sign in
    cast_media_base: str = ""      # how a device reaches this server, e.g. http://192.168.1.10:8100; "" = the address the user opened the page with
    update_check: bool = False     # the admin page asks GitHub once a day for a newer version and security advisories (opt-in)
    update_repo: str = "Erlbon/pluteus"   # owner/name of the repository to ask
    site_port: int = 0             # port of the main site as seen from the LAN when it differs from `port` (Docker: 8100); 0 = port
    uploads_dir: str = ""          # one subfolder per user lives here; "" = uploads switched off
    upload_max_mb: int = 4096      # largest single upload
    upload_quota_mb: int = 0       # most a user may keep in their upload folder; 0 = no limit


# TOML puts every key written after a [table] header INTO that table, so a setting typed under
# [[roots]] by mistake would silently do nothing. Every table's keys are therefore checked.
_SERVER_KEYS = {"host", "port", "page_size", "base_path", "realm", "auth_cache_seconds", "anonymous_user",
                "session_days", "cookie_secure", "trust_proxy", "allowed_hosts", "opds_pse", "show_all_files", "text_view_kb",
                "admin_port", "admin_host", "site_port", "update_check", "update_repo", "share_target", "join_token", "join_user", "admin_url", "library_bases", "subsonic", "subsonic_uploads", "webdav", "kosync", "kobo", "thumbnails", "relay", "relay_streams_user", "relay_streams_total", "relay_key", "relay_allow", "cast", "cast_media_base", "debug"}
_GLOBAL_KEYS = {"exclude", "extensions", "display_strip", "adult_marker", "private_marker", "hidden_marker", "kids_marker", "metadata", "cache_dir",
                "data_dir", "themes_dir", "theme", "uploads_dir", "upload_max_mb", "upload_quota_mb"}
MAX_ARTIST_LEVEL = 5
_ROOT_KEYS = {"name", "path", "notes", "subsonic", "artist_level"}
_USER_KEYS = {"name", "password_hash", "roots", "adult", "upload", "admin", "notes", "child"}
_SERVER_USER_KEYS = {"name", "roots", "adult", "video", "trusted"}      # never upload, admin or notes: a server user cannot have them
_CAST_DEVICE_KEYS = {"name", "address", "kind", "users"}
CAST_KINDS = ("cast",)
_CAST_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}")
_CAST_ADDRESS = re.compile(r"[A-Za-z0-9._-]{1,253}")
UPLOADS_ROOT = "uploads"          # the virtual root every user sees for their own upload folder
_FOLDER_NAME = re.compile(r"^[A-Za-z0-9_-](?:[A-Za-z0-9 _.-]*[A-Za-z0-9_-])?$")
_DEVICE_NAMES = {"con", "prn", "aux", "nul", *("com%d" % i for i in range(1, 10)), *("lpt%d" % i for i in range(1, 10))}


def _is_inside(path: str, root: str) -> bool:
    p = os.path.normcase(os.path.abspath(path))
    r = os.path.normcase(os.path.abspath(root))
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def _flag(table: dict, key: str, default: bool, where: str = "") -> bool:
    """A true/false setting. Only a real TOML boolean counts: `admin = "false"` (a quoted word) used to mean true."""
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError("%s%s must be true or false (without quotes), got %r" % (where + ": " if where else "", key, value))
    return value


def _allowed_roots(table: dict, roots: dict, where: str) -> tuple:
    """The libraries a user or a server user may open, checked against the libraries that exist."""
    allowed = tuple(table.get("roots", ()))
    if ALL_ROOTS in allowed and len(allowed) > 1:
        raise ConfigError("%s: \"*\" (every root) cannot be combined with root names" % where)
    for name in allowed:
        if name != ALL_ROOTS and name not in roots:
            raise ConfigError("%s refers to unknown root %r" % (where, name))
    return allowed


def upload_name_ok(name: str) -> bool:
    """May this user name be a folder name below uploads_dir (on Windows too)?"""
    return bool(_FOLDER_NAME.match(name)) and name.split(".")[0].lower() not in _DEVICE_NAMES


def _in_range(table: dict, key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(table.get(key, default))
    except (TypeError, ValueError):
        raise ConfigError("%s must be a whole number" % key)
    if not low <= value <= high:
        raise ConfigError("%s must be between %d and %d" % (key, low, high))
    return value


_HOST_PORT = re.compile(r"[A-Za-z0-9._-]{1,253}:[0-9]{1,5}")


def _host_ports(value) -> tuple:
    """relay_allow: a list of "host:port" strings (exact, no wildcards, no paths)."""
    if not isinstance(value, (list, tuple)):
        raise ConfigError("relay_allow must be a list of \"host:port\" strings")
    out = []
    for item in value:
        text = str(item).strip().lower()
        if not _HOST_PORT.fullmatch(text) or not 0 < int(text.rsplit(":", 1)[1]) < 65536:
            raise ConfigError("relay_allow entry %r must look like host:port (for example 192.168.1.99:9191)" % (item,))
        out.append(text)
    return tuple(out)


def _check_uploads(uploads_dir: str, roots: dict, users: dict, opts: dict) -> None:
    """Every user's upload folder is uploads_dir/<user name>, so the folder must be separate from everything else
    pluteus serves or keeps, and user names must be usable (and distinct) as Windows folder names."""
    for r in roots.values():
        if _is_inside(uploads_dir, r.path) or _is_inside(r.path, uploads_dir):
            raise ConfigError("uploads_dir %r and root %r overlap: uploads must live in their own folder, outside "
                              "the library" % (uploads_dir, r.name))
    for label in ("data_dir", "cache_dir", "themes_dir"):
        value = str(opts.get(label, ""))
        if value and _is_inside(value, uploads_dir):
            raise ConfigError("%s %r is inside uploads_dir %r: users could then list pluteus's own files"
                              % (label, value, uploads_dir))
    seen = {}
    for name, user in users.items():
        if not user.upload:
            continue
        if not upload_name_ok(name):
            raise ConfigError("user name %r cannot be used with uploads_dir: it becomes a folder name, so use letters, "
                              "digits, space, - _ . only (no leading/trailing dot or space, no CON/NUL/COM1...). "
                              "Rename the user, or set upload = false for them" % name)
        if name.lower() in seen:
            raise ConfigError("users %r and %r would share one upload folder (Windows ignores letter case)"
                              % (seen[name.lower()], name))
        seen[name.lower()] = name


def _check_keys(table: dict, allowed: set, where: str) -> None:
    for key in table:
        if key not in allowed:
            hint = ""
            if key in _SERVER_KEYS | _GLOBAL_KEYS:
                hint = " (it is a setting: put it in [server], or above the first [table] header)"
            raise ConfigError("unknown key %r in %s%s" % (key, where, hint))


def parse_config(data: dict, check_roots: bool = True) -> Config:
    from .fs import longpath

    _check_keys(data, {"server", "roots", "users", "server_users", "cast_devices"} | _GLOBAL_KEYS, "the top level")
    server = data.get("server", {})
    _check_keys(server, _SERVER_KEYS | _GLOBAL_KEYS, "[server]")
    # Settings may live in [server] or above the first table header; [server] wins.
    opts = {**{k: data[k] for k in _GLOBAL_KEYS if k in data}, **server}
    roots = {}
    for r in data.get("roots", []):
        _check_keys(r, _ROOT_KEYS, "[[roots]] %r" % r.get("name", "?"))
        name, path = r.get("name", ""), r.get("path", "")
        if not _NAME_RE.match(name):
            raise ConfigError("root name %r must use only letters, digits, - and _" % name)
        if name in roots:
            raise ConfigError("duplicate root name %r" % name)
        if name == UPLOADS_ROOT:
            raise ConfigError("the root name %r is reserved for the personal upload folders" % name)
        if check_roots and not os.path.isdir(longpath(path)):
            raise ConfigError("root %r: %r is not a folder" % (name, path))
        notes = str(r.get("notes", ""))
        if notes not in ("", "edit"):
            raise ConfigError("root %r: notes must be \"edit\" or left out" % name)
        subsonic = _flag(r, "subsonic", True, "root %r" % name)
        level = r.get("artist_level", 1)
        if not isinstance(level, int) or isinstance(level, bool) or not 1 <= level <= MAX_ARTIST_LEVEL:
            raise ConfigError("root %r: artist_level must be a whole number from 1 to %d" % (name, MAX_ARTIST_LEVEL))
        roots[name] = Root(name, path, notes, subsonic, level)
    if not roots:
        raise ConfigError("no [[roots]] defined")

    users = {}
    for u in data.get("users", []):
        _check_keys(u, _USER_KEYS, "[[users]] %r" % u.get("name", "?"))
        name = u.get("name", "")
        if not name or ":" in name:
            raise ConfigError("user name %r must be non-empty and contain no colon" % name)
        if name in users:
            raise ConfigError("duplicate user %r" % name)
        if not str(u.get("password_hash", "")).startswith("scrypt$"):
            raise ConfigError("user %r needs a password_hash (run: python -m pluteus hash-password)" % name)
        where = "user %r" % name
        allowed = _allowed_roots(u, roots, where)
        users[name] = User(name, u["password_hash"], allowed, _flag(u, "adult", False, where), _flag(u, "upload", True, where),
                           _flag(u, "admin", False, where), False, _flag(u, "notes", False, where), _flag(u, "child", False, where))
    if not users:
        raise ConfigError("no [[users]] defined")

    server_users = {}
    for s in data.get("server_users", []):
        _check_keys(s, _SERVER_USER_KEYS, "[[server_users]] %r" % s.get("name", "?"))
        name = s.get("name", "")
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise ConfigError("server user name %r must use only letters, digits, - and _" % name)
        if name.casefold() in {n.casefold() for n in (*users, *server_users)}:       # a .private file names people in any letter case
            raise ConfigError("server user %r has the same name as another user (upper and lower case count as the same)" % name)
        where = "server user %r" % name
        server_users[name] = ServerUser(name, _allowed_roots(s, roots, where), _flag(s, "adult", False, where), _flag(s, "video", False, where),
                                        _flag(s, "trusted", False, where))

    cast_devices = []
    for s in data.get("cast_devices", []):
        _check_keys(s, _CAST_DEVICE_KEYS, "[[cast_devices]] %r" % s.get("name", "?"))
        device_name = str(s.get("name", ""))
        if not _CAST_NAME.fullmatch(device_name):
            raise ConfigError("cast device name %r must use letters, digits, space, - _ . only (at most 40)" % device_name)
        if any(device_name == c.name for c in cast_devices):
            raise ConfigError("duplicate cast device %r" % device_name)
        address = str(s.get("address", ""))
        if not _CAST_ADDRESS.fullmatch(address):
            raise ConfigError("cast device %r needs an address (its IP address, for example 192.168.1.50)" % device_name)
        kind = str(s.get("kind", "cast"))
        if kind not in CAST_KINDS:
            raise ConfigError("cast device %r: kind must be one of %s" % (device_name, ", ".join(CAST_KINDS)))
        device_users = tuple(str(n) for n in s.get("users", ()))
        for n in device_users:
            if n not in users:
                raise ConfigError("cast device %r refers to unknown user %r" % (device_name, n))
        cast_devices.append(CastDevice(device_name, address, kind, device_users))
    cast_media_base = str(server.get("cast_media_base", "")).strip().rstrip("/")
    if cast_media_base and not re.fullmatch(r"https?://[A-Za-z0-9.\[\]:-]+", cast_media_base):
        raise ConfigError("cast_media_base must look like http://192.168.1.10:8100 (scheme, host and port, no path), got %r" % cast_media_base)

    anonymous_user = str(server.get("anonymous_user", ""))
    if anonymous_user and anonymous_user not in users:
        raise ConfigError("anonymous_user %r is not a defined user" % anonymous_user)
    base_path = str(server.get("base_path", "")).rstrip("/")
    if base_path and not base_path.startswith("/"):
        raise ConfigError("base_path must start with /")
    extensions = tuple(e.lower() if e.startswith(".") else "." + e.lower()
                       for e in opts.get("extensions", DEFAULT_EXTENSIONS))
    excludes = frozenset(n.lower() for n in (*DEFAULT_EXCLUDES, *opts.get("exclude", ())))
    strip = opts.get("display_strip", DEFAULT_DISPLAY_STRIP)
    try:
        re.compile(strip)
    except re.error as e:
        raise ConfigError("display_strip is not a valid regex: %s" % e)
    if _flag(server, "show_all_files", True):
        # Every file under a root is listed and downloadable in this mode, so pluteus's own files (the sessions in
        # state.sqlite3!) must never sit inside one.
        for label in ("data_dir", "cache_dir", "themes_dir"):
            value = str(opts.get(label, ""))
            for r in roots.values():
                if value and _is_inside(value, r.path):
                    raise ConfigError("%s %r is inside root %r: with show_all_files its files would be listed and "
                                      "downloadable. Move it outside the library (or set show_all_files = false)"
                                      % (label, value, r.name))
    admin_port = _in_range(server, "admin_port", 0, 0, 65535)
    if admin_port:
        if not any(u.admin for u in users.values()):
            raise ConfigError("admin_port is set but no user has admin = true: nobody could sign in to the admin page")
        if admin_port == _in_range(server, "port", 8080, 1, 65535):
            raise ConfigError("admin_port must differ from port")
    uploads_dir = str(opts.get("uploads_dir", ""))
    if uploads_dir:
        _check_uploads(uploads_dir, roots, users, opts)
    theme = str(opts.get("theme", "default"))
    if not re.match(r"^[A-Za-z0-9_-]{1,40}$", theme):
        raise ConfigError("theme %r must use only letters, digits, - and _" % theme)
    session_days = int(server.get("session_days", 30))
    if session_days < 1:
        raise ConfigError("session_days must be at least 1")
    secure = server.get("cookie_secure", "auto")
    secure = {True: "always", False: "never"}.get(secure, secure)
    if secure not in ("auto", "always", "never"):
        raise ConfigError('cookie_secure must be "auto", "always" or "never" (or true/false)')
    return Config(
        roots=roots, users=users, server_users=server_users,
        data_dir=str(opts.get("data_dir", "")), themes_dir=str(opts.get("themes_dir", "")), theme=theme,
        session_days=session_days, cookie_secure=secure, trust_proxy=_flag(server, "trust_proxy", False),
        allowed_hosts=tuple(str(h).strip().lower() for h in server.get("allowed_hosts", ()) if str(h).strip()),
        opds_pse=_flag(server, "opds_pse", True),
        show_all_files=_flag(server, "show_all_files", True),
        text_view_kb=max(16, int(server.get("text_view_kb", 1024))),
        admin_port=admin_port, admin_host=str(server.get("admin_host", "127.0.0.1")),
        site_port=_in_range(server, "site_port", 0, 0, 65535),
        cast=_flag(server, "cast", False), cast_devices=tuple(cast_devices), cast_media_base=cast_media_base,
        relay=_flag(server, "relay", False), debug=_flag(server, "debug", False), relay_streams_user=_in_range(server, "relay_streams_user", 2, 1, 50),
        relay_streams_total=_in_range(server, "relay_streams_total", 6, 1, 500), relay_key=str(server.get("relay_key", "")), relay_allow=_host_ports(server.get("relay_allow", ())),
        library_bases=tuple(str(b) for b in server.get("library_bases", ())), admin_url=_admin_url(server.get("admin_url", "")), join_token=str(server.get("join_token", "")), join_user=str(server.get("join_user", "")),
        share_target=_flag(server, "share_target", True), subsonic=_flag(server, "subsonic", False), subsonic_uploads=_flag(server, "subsonic_uploads", True), webdav=_flag(server, "webdav", False), kosync=_flag(server, "kosync", False), kobo=_flag(server, "kobo", False), thumbnails=_flag(server, "thumbnails", False), update_check=_flag(server, "update_check", False), update_repo=_repo_name(server.get("update_repo", "Erlbon/pluteus")),
        host=str(server.get("host", "127.0.0.1")), port=_in_range(server, "port", 8080, 1, 65535),
        page_size=_in_range(server, "page_size", 50, 1, 1000), base_path=base_path,
        display_strip=strip, extensions=extensions, excludes=excludes,
        adult_marker=str(opts.get("adult_marker", ".adult")),
        private_marker=str(opts.get("private_marker", ".private")),
        hidden_marker=str(opts.get("hidden_marker", ".hidden")),
        kids_marker=str(opts.get("kids_marker", ".kids")),
        realm=str(server.get("realm", "pluteus")),
        auth_cache_seconds=int(server.get("auth_cache_seconds", 300)),
        anonymous_user=anonymous_user,
        metadata=_flag(opts, "metadata", True),
        cache_dir=str(opts.get("cache_dir", "")),
        uploads_dir=uploads_dir,
        upload_max_mb=_in_range(opts, "upload_max_mb", 4096, 1, 10_000_000),
        upload_quota_mb=_in_range(opts, "upload_quota_mb", 0, 0, 100_000_000),
    )


def _repo_name(value) -> str:
    from .updatecheck import REPO_RE
    if not isinstance(value, str) or not REPO_RE.fullmatch(value):
        raise ConfigError("update_repo must look like owner/name, got %r" % (value,))
    return value


def _admin_url(value) -> str:
    value = str(value or "").strip()
    if value and not re.fullmatch(r"https?://[A-Za-z0-9.\[\]:-]+(/[A-Za-z0-9._~/-]*)?", value):
        raise ConfigError("admin_url must look like http://host:8101/ (letters, digits, dots, colons and dashes), got %r" % value)
    return value


def users_without_folders(cfg: Config) -> list:
    """Names of users who can sign in but may open no folder (no roots list): usually a config written for the older
    rule where 'no list' meant every folder. Reported at start-up and by check-config."""
    return [u.name for u in cfg.users.values() if not u.roots]


def _toml_hint(message: str, raw: bytes) -> str:
    """A plain-words hint for the two TOML slips seen most: a setting written twice, and curly quotes pasted from a chat or a word processor."""
    if "Cannot overwrite a value" in message:
        return (". A setting is written twice in the same table: each setting may appear only once. Look for a second copy of the same name near that line "
                "(for a list such as relay_allow, put every entry in ONE line: [\"a:1\", \"b:2\"])")
    text = raw.decode("utf-8", "replace")
    if any(c in text for c in "“”‘’"):
        return ". The file contains curly quotes (“ ”); TOML needs plain straight quotes (\")"
    return ""


PATH_KEYS = ("data_dir", "cache_dir", "themes_dir", "uploads_dir")


def resolve_relative_paths(data: dict, config_path: str) -> dict:
    """Pluteus's own folders (data_dir, cache_dir, themes_dir, uploads_dir) written as relative paths are read relative to the
    folder that holds the config file, not to the folder Pluteus happened to be started from. So a settings folder such as
    F:\\Pluteus with data_dir = "data" can be moved or restored as a whole (after reinstalling Windows) and still works.
    Absolute paths and empty values are left as they are; library paths ([[roots]]) are not touched."""
    base = os.path.dirname(os.path.abspath(config_path))

    def fix(table: dict) -> dict:
        out = dict(table)
        for key in PATH_KEYS:
            value = out.get(key)
            if isinstance(value, str) and value and not os.path.isabs(value):
                out[key] = os.path.normpath(os.path.join(base, os.path.expanduser(value)))
        return out

    data = fix(data)
    if isinstance(data.get("server"), dict):
        data["server"] = fix(data["server"])
    return data


def load_config(path: str, check_roots: bool = True) -> Config:
    try:
        with open(path, "rb") as f:
            raw = f.read()
        data = tomllib.loads(raw.decode("utf-8-sig"))     # -sig: Windows editors and PowerShell often add a BOM
    except OSError as e:
        raise ConfigError("cannot read %s: %s" % (path, e))
    except UnicodeDecodeError as e:
        raise ConfigError("%s is not UTF-8 text: %s" % (path, e))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError("%s is not valid TOML: %s%s" % (path, e, _toml_hint(str(e), raw)))
    cfg = parse_config(resolve_relative_paths(data, path), check_roots)
    check_config_paths(cfg, path)
    return cfg


def check_config_paths(cfg: Config, path: str) -> None:
    """The config file (and the config.toml.bak the editors keep beside it) must not sit inside anything pluteus serves:
    not in uploads_dir and not in a library, whether or not show_all_files is on. Both files hold the password hashes.
    Called by load_config and by every editor before it writes (useredit.validate), so the admin page cannot save a
    configuration that the next start would refuse."""
    for own in (path, path + ".bak"):
        if cfg.uploads_dir and _is_inside(own, cfg.uploads_dir):
            raise ConfigError("the config file %r is inside uploads_dir: users could list it (it holds password hashes)" % path)
        for r in cfg.roots.values():
            if _is_inside(own, r.path):
                raise ConfigError("the config file %r is inside root %r: it would be listed and downloadable there "
                                  "(it holds password hashes). Move it out of the library, or pick another folder "
                                  "for the library" % (path, r.name))
