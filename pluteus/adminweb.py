"""HTML for the admin pages (status, security, users). Same look as the rest of pluteus (base.css and the theme); every
value that comes from outside (names, paths, addresses) is escaped, and nothing from a query string is ever echoed:
results are fixed sentences chosen by a code."""
from __future__ import annotations

import contextvars
import functools
import re
import time
from html import escape
from pathlib import Path

import mistune

from . import __version__
from .state import StateDB
from .web import Ctx, _size, layout, scheme_button

NAV = (("status", "/", "Status", "status"), ("libraries", "/libraries", "Libraries", "libraries"), ("security", "/security", "Security", "security"),
       ("users", "/users", "Users", "users"), ("debug", "/debug", "Debug", "debug"))
FLASH = {
    "unlocked": "The lock is cleared.", "nothing": "There was nothing to clear.", "forgot": "That device is forgotten.",
    "signedout": "Signed out everywhere (sessions and known devices removed).",
    "libadded": "Library added. It is available now.", "libremoved": "Library removed. Nothing on disk was touched.",
    "libsubsonic": "Saved. Only the ticked folders are available to Subsonic from now on (the apps' lists refresh within two minutes).",
    "added": "User added.", "password": "Password changed.", "access": "Access saved.", "removed": "User removed.", "keyrevoked": "App key revoked.", "serverkeyrevoked": "Server key revoked. It no longer works.",
    "serveradded": "Server user added. It is in force now: make an invite for it.", "serverremoved": "Server user removed, with its key and invite.",
    "linked": "Linked. The two servers swapped the key between themselves; it is kept sealed here and nobody sees it.",
    "unlinked": "Removed here. To cut that server off at its own end, revoke the key there.",
    "linkedseen": "Saved. Only the ticked users see that server's folders from the home page.",
    "linkedtrust": "Saved. When it is ticked, this server tells that server who is reading; it counts only if that server has marked this link as its own.",
    "servertrust": "Saved. In force now.",
    "copyopen": "A copy of this server's users is open for ten minutes: the administrator of that server can now import them.", "debugon": "Debug logging is on for 15 minutes.",
    "debugoff": "Debug logging is off.", "debugcleared": "The debug lines are cleared.", "stopped": "That stream is stopped.",
}


def ago(ts: float, now: float | None = None) -> str:
    seconds = max(0, int((time.time() if now is None else now) - ts))
    if seconds < 90:
        return "just now"
    for limit, unit, size in ((5400, "min", 60), (172800, "h", 3600), (10 ** 9, "days", 86400)):
        if seconds < limit:
            return "%d %s ago" % (round(seconds / size), unit)
    return ""


def duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return "%d d %d h" % (days, hours)
    return "%d h %d min" % (hours, minutes) if hours else "%d min" % minutes


current_site_link: contextvars.ContextVar = contextvars.ContextVar("current_site_link", default="")    # set per request


def _header(active: str) -> str:
    # Two rows on a wide screen (name and the tools, then the tabs with their labels); one row of icons on a phone (base.css).
    links = "".join("<a class='pl-admin-tab%s' href='%s' title='%s' aria-label='%s'><span class='pl-icon pl-i-%s'></span><span class='pl-lbl'>%s</span></a>"
                    % (" pl-admin-on" if key == active else "", path, label, label, icon, label) for key, path, label, icon in NAV)
    site = current_site_link.get()
    # The right-hand side is laid out like the main site's bar: the link to the other site ("Admin" there, "Pluteus" here),
    # contrast button, then Sign out.
    other = ("<a class='pl-btn pl-bar-link' href='%s' title='Pluteus' aria-label='Pluteus'><span class='pl-icon pl-i-external'></span>"
             "<span class='pl-lbl'>Pluteus</span></a>" % escape(site)) if site else ""
    return ("<header class='pl-bar pl-admin-bar'><span class='pl-brand'>Pluteus<span class='pl-lbl'> Admin</span></span> <span class='pl-muted pl-ver'>%s</span>"
            "<nav class='pl-admin-nav'>%s</nav><span class='pl-spacer'></span>%s%s"
            "<form class='pl-inline' method='post' action='/logout'>"
            "<button class='pl-btn pl-bar-link' type='submit' title='Sign out' aria-label='Sign out'>"
            "<span class='pl-icon pl-i-logout'></span><span class='pl-lbl'>Sign out</span></button></form></header>"
            % (escape(__version__), links, other, scheme_button()))


def signed_out_page(ctx: Ctx) -> str:
    return layout("Pluteus Admin: signed out", "<main class='pl-card pl-admin-box'><h1>Signed out</h1>"
                  "<p>Your browser has forgotten the login for this page.</p><p><a class='pl-btn' href='/'>Sign in again</a></p></main>",
                  ctx, bar=False)


def page(ctx: Ctx, title: str, active: str, body: str, flash: str = "", error: str = "", scripts: tuple = ()) -> str:
    note = ""
    if error:
        note = "<p class='pl-error' role='alert'>%s</p>" % escape(error[:1].upper() + error[1:])
    elif flash in FLASH:
        note = "<p class='pl-flash' role='status'>%s</p>" % escape(FLASH[flash])
    main = ("<main class='pl-main pl-admin'><h1>%s</h1>%s%s"
            "<p class='pl-muted pl-foot'>This page is only for the local network: do not route or forward its port to the "
            "internet.</p></main>" % (escape(title), note, body))
    return layout("Pluteus Admin: " + title, _header(active) + main, ctx, bar=False,
                  scripts=(ctx.urls.static("uploads.js"),) + tuple(scripts))


def _table(headers: list, rows: list, empty: str, labels: bool = False, cls: dict | None = None) -> str:
    """labels=True: each cell also carries its column name, which a phone shows in front of the value (base.css) because the
    header row is hidden there; leave it off where the values explain themselves (names, paths). cls maps a column number to CSS classes
    for its cells, used by the phone layout (base.css): pl-split draws a rule above the cell, pl-rule below it, pl-half makes it half width."""
    if not rows:
        return "<p class='pl-muted'>%s</p>" % escape(empty)
    head = "".join("<th>%s</th>" % escape(h) for h in headers)

    def cell(i: int, value) -> str:
        label = " data-label='%s'" % escape(headers[i]) if labels and headers[i] else ""
        return "<td%s%s>%s</td>" % (label, " class='%s'" % cls[i] if cls and i in cls else "", value)
    return "<div class='pl-admin-scroll'><table class='pl-admin-table'><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>" % (
        head, "".join("<tr>%s</tr>" % "".join(cell(i, c) for i, c in enumerate(row)) for row in rows))


def _post(action: str, fields: dict, label: str, confirm: str = "", danger: bool = False) -> str:
    hidden = "".join("<input type='hidden' name='%s' value='%s'>" % (escape(k), escape(str(v))) for k, v in fields.items())
    data = " data-confirm='%s'" % escape(confirm) if confirm else ""
    return ("<form class='pl-inline' method='post' action='%s'%s>%s<button class='pl-btn pl-btn-small%s' type='submit'>%s</button></form>"
            % (escape(action), data, hidden, " pl-btn-danger" if danger else "", escape(label)))


USER_ICON = ("<svg class='pl-user-icon' viewBox='0 0 24 24' width='16' height='16' aria-hidden='true' fill='none' "
             "stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>"
             "<circle cx='12' cy='8' r='4'/><path d='M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7'/></svg>")


def _box(title: str, inner: str) -> str:
    return "<section class='pl-card pl-admin-box'><h2>%s</h2>%s</section>" % (escape(title), inner)


# ---- status ----------------------------------------------------------------------------------------------------------------
SLOW_SECONDS = 2.0          # a library that takes longer than this to answer a listing is shown yellow
LOW_DISK = 0.05             # less than this share of a disk free is shown yellow
_LIGHT_CLASS = {"ok": "pl-dot-ok", "warn": "pl-dot-warn", "bad": "pl-dot-bad", "off": "pl-dot-off"}


def _light(level: str, text: str) -> str:
    """A traffic-light dot ('ok' green, 'warn' yellow, 'bad' red) followed by a short text."""
    return "<span class='pl-dot %s'></span>%s" % (_LIGHT_CLASS[level], escape(text))


def _disk_level(free, total):
    """('warn', 'low disk space') when under LOW_DISK is free, else None."""
    if free is not None and total and free / total < LOW_DISK:
        return "warn", "low disk space"
    return None


def _root_light(r: dict) -> str:
    if not r["ok"]:
        return _light("bad", "NOT available")
    if r.get("empty"):
        # in Docker a drive that was not there when the container started is mounted as an empty folder, and that reads fine
        return _light("warn", "empty: drive not mounted?")
    if r.get("seconds", 0) > SLOW_SECONDS:
        return _light("warn", "slow (%.1f s)" % r["seconds"])
    low = _disk_level(r["free"], r["total"])
    return _light(*low) if low else _light("ok", "ok")


def _update_cell(u) -> str:
    """The note beside the version: up to date, a newer one exists, a security advisory, or why we do not know."""
    if not u:
        return "<span class='pl-muted'>update check is off (update_check in config.toml)</span>"
    state = u.get("state")
    if state == "security":
        return _light("bad", "security issue in this version")
    if state == "update":
        from .updatecheck import download, install_kind, parse_version
        latest = u.get("latest") or ""
        what, url = download(install_kind(), latest) if parse_version(latest) else ("", "")
        if url:
            return _light("warn", "%s is available: " % latest) + "<a href='%s'>%s</a>" % (escape(url, quote=True), escape(what))
        return _light("warn", "%s is available (git pull, then docker compose build --pull and docker compose up -d)" % (latest or "a newer version"))
    if state == "ok":
        return _light("ok", "up to date")
    return _light("off", "checking..." if state == "checking" else "could not check for updates")


def _security_alert(u) -> str:
    """A red notice above everything for each published advisory that names this version."""
    out = ""
    for adv in (u or {}).get("advisories", []):
        link = adv.get("url", "")
        details = (" <a href='%s' target='_blank' rel='noopener'>Details</a>" % escape(link)
                   if link.startswith("https://github.com/") else "")
        fixed = " Fixed in %s." % escape(adv["fixed"]) if adv.get("fixed") else ""
        out += ("<p class='pl-error' role='alert'><strong>Security issue in this version:</strong> %s (%s%s).%s%s</p>"
                % (escape(adv.get("summary") or "see the advisory"), escape(adv.get("id", "")),
                   ", " + escape(adv["severity"]) if adv.get("severity") else "", fixed, details))
    return out


def _services_box(services) -> str:
    """Which optional servers this installation answers, the config line that switches each one, and the address apps use."""
    if not services:
        return ""
    rows = []
    for s in services:
        if s["on"]:
            state = _light("ok", "on")
        else:
            state = _light("off", "off")
        if s["on"] and s["address"]:
            address = "<code>%s</code>" % escape(s["address"])
        elif not s["on"] and s["setting"]:
            # a service that is off says what is missing, in its own column, in one line: "webdav = not set in config.toml"
            address = "<span class='pl-muted'><code>%s = not set in config.toml</code></span>" % escape(s["setting"].split("=")[0].strip())
        else:
            address = "<span class='pl-muted'>&ndash;</span>"
        keys = escape(s["keys"]) if (s["on"] and s["keys"]) else "<span class='pl-muted'>&ndash;</span>"
        rows.append([escape(s["name"]), state, address, keys])
    note = ("<p class='pl-muted'>Switch a service on with its line under <code>[server]</code> in <code>config.toml</code> and restart. "
            "The address is added to your site address (the part before it).</p>")
    return _box("Services", _table(["Service", "State", "Address", "Login"], rows, "", labels=True) + note)


def _relay_box(r) -> str:
    """The stream relay: what is open now (with a Stop), what each user has carried since the start, and who has stored streams (counts only)."""
    if not r:
        return ""
    if r["key_id"]:
        key = _light("ok", "key from %s" % escape(r["key_source"])) + " <span class='pl-muted'>&middot; fingerprint <code>%s</code></span>" % escape(r["key_id"])
    else:
        key = _light("bad", "stored streams off") + " <span class='pl-muted'>&middot; %s</span>" % escape(r["problem"] or "no key")
    now = time.time()
    def quality(s: dict) -> list:
        """Rate and the two kinds of stall: the SOURCE being silent for over a second, and the BROWSER'S connection taking over a second to take data."""
        seconds = max(1.0, now - s["since"])
        rate = "%.0f kB/s" % (s["bytes"] / 1024 / seconds)
        source = ("<span class='pl-error'>%d (longest %.1f s)</span>" % (s["stalls"], s["longest"])) if s["stalls"] else "0"
        browser = ("<span class='pl-error'>%d</span>" % s["slow_client"]) if s["slow_client"] else "0"
        return [rate, source, browser]
    rows = [[escape(s["user"]), escape(s["kind"]), escape(s["label"]), escape(ago(s["since"], now)), _size(s["bytes"]), *quality(s),
             _post("/relay/stop", {"id": s["id"]}, "Stop", "Stop this stream? The listener's player will end.", True)] for s in r["open"]]
    open_html = _table(["User", "Kind", "Station (file#number)", "Since", "Carried", "Rate", "Source stalls", "Slow browser link", ""], rows, "No audio stream is open.", labels=True)
    open_help = ("<p class='pl-muted'>If a stream keeps stopping, look here for the cause. <b>Source stalls</b>: the source sent nothing for more than a second. "
                 "The problem is at the provider. <b>Slow browser link</b>: Pluteus had the data, but the connection to the listener was too slow "
                 "(the upload speed or the proxy).</p>") if rows else ""
    channel_rows = [[escape(user), escape(label), _post("/relay/stop-channel", {"user": user, "key": label}, "Stop",
                                                          "Stop this channel? It stays refused for two minutes.", True)] for user, label in r["channels"]]
    channels = _table(["User", "TV channel (file#number)", ""], channel_rows, "") if channel_rows else ""
    totals = ", ".join("%s %s" % (escape(n), _size(b)) for n, b in sorted(r["totals"].items())) or "nothing yet"
    stored = ", ".join("%s (%d)" % (escape(n), c) for n, c in sorted(r["stored"].items())) or "none"
    return _box("Stream relay", "<p>%s &middot; limits %d per user, %d in all</p>%s%s%s<p>Carried since the start: %s.</p>"
                "<p>Stored streams (logins and headers, encrypted; counts only): %s.</p>" % (key, r["per_user"], r["total"], open_html, open_help, channels, totals, stored))


def status_page(ctx: Ctx, d: dict) -> str:
    n = d.get("names", {})

    def counted(counts: dict) -> str:
        return escape(", ".join("%s (%d)" % (name, c) if c > 1 else name for name, c in sorted(counts.items())))

    facts = _table(["", "", ""], [["Version", escape(d["version"]), _update_cell(d.get("update"))], ["Python", escape(d["python"]), ""],
                                  ["Running for", escape(duration(d["uptime"])), ""],
                                  ["RAR and 7z comics", _light("ok", "bsdtar found") if d.get("bsdtar") else _light("warn", "bsdtar not found: CBR and CB7 files cannot be read in the reader (CBZ and CBT still can)"), ""],
                                  ["Users", str(d["counts"]["users"]), escape(", ".join(n.get("users", [])))],
                                  ["Active sessions", str(d["counts"]["sessions"]), counted(n.get("sessions", {}))],
                                  ["Known devices", str(d["counts"]["devices"]), counted(n.get("devices", {}))],
                                  ["Locked names", str(d["counts"]["locked"]), escape(", ".join(n.get("locked", [])))]], "")
    facts += "<p><a href='/about'>About pluteus, credits and the changelog</a></p>"
    services = _services_box(d.get("services"))
    boxes = [_box("Server", facts)] + ([services] if services else []) + ([_relay_box(d.get("relay"))] if d.get("relay") else [])
    st = d["state"]
    backup = "newest %s" % ago(st["newest_backup"]) if st["newest_backup"] else "none yet"
    if not st["persistent"]:
        light, where = _light("bad", "memory only"), "lost on restart (set data_dir)"
    elif not st["backups"]:
        light, where = _light("warn", "no backup yet"), "<code>%s</code>" % escape(st["path"])
    else:
        light, where = _light("ok", "ok"), "<code>%s</code>" % escape(st["path"])
    boxes.append(_box("State (sessions, progress)", "<p>%s &middot; %s &middot; %s &middot; %d backup(s), %s</p>"
                      % (light, where, _size(st["size"]), st["backups"], escape(backup))))
    boxes.append("<p class='pl-version pl-muted'>pluteus %s</p>" % escape(__version__))        # the top bar has no room for it on a phone
    return page(ctx, "Status", "status", _security_alert(d.get("update")) + "".join(boxes))


# ---- about ------------------------------------------------------------------------------------------------------------------
REPO_URL = "https://github.com/Erlbon/pluteus"
VENDORED = (("hls.js (live TV)", "hlsjs"), ("mpegts.js (live TV)", "mpegtsjs"), ("epub.js (the EPUB reader)", "epubjs"),
            ("JSZip (the EPUB reader)", "jszip"))


@functools.lru_cache(maxsize=1)
def _changelog_sections() -> tuple:
    """The shipped CHANGELOG.md as (heading, markdown body) pairs, newest first; () if the file is not there."""
    try:
        text = Path(__file__).with_name("CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return ()
    parts = re.split(r"^## ", text, flags=re.M)[1:]
    return tuple((heading.strip(), body) for heading, _, body in (part.partition("\n") for part in parts))


def _changelog_box() -> str:
    sections = _changelog_sections()
    if not sections:
        return _box("Changelog", "<p class='pl-muted'>The changelog file is not part of this installation.</p>")
    md = mistune.create_markdown(escape=True)          # raw HTML in the file is shown as text, never run
    out = []
    for heading, body in sections:
        current = heading.startswith("Unreleased") or heading.split(" ")[0] == __version__
        out.append("<details class='pl-changelog'%s><summary>%s</summary>%s</details>"
                   % (" open" if current else "", escape(heading), md(body)))
    return _box("Changelog", "".join(out))


def about_page(ctx: Ctx, update=None, static=lambda path: "/" + path) -> str:
    licences = "".join("<li>%s: <a href='%s'>licence</a></li>" % (escape(name), escape(static("vendor/LICENSE-%s.txt" % key)))
                       for name, key in VENDORED)
    about = ("<p><strong>pluteus %s</strong> %s</p>"
             "<p>A filesystem-first server for books, comics, music, radio, TV channels and video, with apps (OPDS, Subsonic, WebDAV, KOReader) "
             "and a web reader and player.</p>"
             "<p class='pl-muted'>A <em>pluteus</em> is the sloped reading desk of a medieval library, and the low screen wall between two columns.</p>"
             "<p>MIT licence. Copyright &copy; 2026 Erlbon. <a href='%s' target='_blank' rel='noopener'>Source, issues and releases on GitHub</a>.</p>"
             % (escape(__version__), _update_cell(update), REPO_URL))
    credits = ("<p>Radio and TV channels are found in two public directories, "
               "<a href='https://www.radio-browser.info/' target='_blank' rel='noopener'>radio-browser.info</a> and "
               "<a href='https://github.com/iptv-org/iptv' target='_blank' rel='noopener'>iptv-org</a>, "
               "searched from your own browser; nothing from them is stored except the stations you save.</p>"
               "<p>Included software:</p><ul>%s</ul>"
               "<p class='pl-muted'>Python packages used by the server (Starlette, uvicorn, mistune, Pillow, tinytag, qrcodegen) keep their own licences.</p>" % licences)
    return page(ctx, "About", "status", _box("About", about) + _box("Credits", credits) + _changelog_box())


# ---- libraries --------------------------------------------------------------------------------------------------------------
def _uploads_box(up) -> str:
    if not up:
        return ""
    rows = [[escape(u["name"]), _size(u["size"])] for u in up["users"]]
    space = "%s free of %s" % (_size(up["free"]), _size(up["total"])) if up["free"] is not None else ""
    quota = "no per-user limit" if not up["quota_mb"] else "limit %d MB per user" % up["quota_mb"]
    low = _disk_level(up["free"], up["total"])
    light = _light(*low) if low else _light("ok", "ok")
    return _box("Uploads", "<p>%s &middot; Folder <code>%s</code> &middot; %s &middot; %s</p>%s"
                % (light, escape(up["dir"]), escape(space), escape(quota), _table(["User", "Size"], rows, "Nothing uploaded yet.")))


def libraries_page(ctx: Ctx, roots: list, can_browse: bool, can_edit: bool, flash: str = "", error: str = "", up=None, music=None) -> str:
    if not can_edit:
        return page(ctx, "Libraries", "libraries", "<p>This server was started without a configuration file, so libraries cannot be "
                    "changed here.</p>" + _uploads_box(up), flash, error)
    rows = []
    for r in roots:
        space = "%s free of %s" % (_size(r["free"]), _size(r["total"])) if r["free"] is not None else ""
        rows.append([escape(r["name"]), "<code>%s</code>" % escape(r["path"]),
                     _root_light(r), escape(space),
                     _post("/libraries/remove", {"name": r["name"]}, "Remove",
                           "Remove the library %s? Its files stay on the disk and reading progress stays on the server. Nobody can open it "
                           "here until you add it again." % r["name"], True)])
    table = _table(["Name", "Folder", "State", "Disk", ""], rows, "No libraries.")
    browse = ("<button class='pl-btn' type='button' id='lib-browse'>Browse folders&hellip;</button>"
              "<div class='pl-picker' id='lib-picker' data-browse='/libraries/browse' hidden></div>") if can_browse else (
        "<p class='pl-muted'>The folder picker is off here: type the path. (In Docker it is the path inside the container, for "
        "example <code>/library/music</code>, and the folder must be mounted in <code>docker-compose.yml</code>. Set "
        "<code>library_bases</code> in <code>config.toml</code> to enable the picker below your mounted folders.)</p>")
    add = ("<form class='pl-admin-form' method='post' action='/libraries/add'>"
           "<label class='pl-field'><span>Folder</span><input type='text' name='path' id='lib-path' autocapitalize='off' required "
           "placeholder='D:/Music or /home/me/music'></label>%s"
           "<label class='pl-field'><span>Name (letters, digits, - and _)</span>"
           "<input type='text' name='name' id='lib-name' autocapitalize='off' required placeholder='music'></label>"
           "<button class='pl-btn pl-btn-primary' type='submit'>Add library</button></form>" % browse)
    note = ("<p class='pl-muted'>A new library is available as soon as you add it. Users whose folders are set to <strong>All "
            "folders</strong> see it at once; for the others tick it on the Users tab. Pluteus only reads these folders, unless a library has "
            "<code>notes = \"edit\"</code> in <code>config.toml</code>: then users with the Notes right can write, replace and delete its "
            "note files.</p>")
    scripts = (ctx.urls.static("admin-libraries.js"),) if can_browse else ()
    return page(ctx, "Libraries", "libraries", _box("Libraries", table + note) + _music_box(roots, up, music) + _box("Add a library", add)
                + _uploads_box(up), flash, error, scripts)


def _music_box(roots: list, up, music) -> str:
    """Which libraries music apps (the Subsonic API) see: a tick per library and one for the upload folders."""
    if music is None:
        return ""
    boxes = "".join("<label class='pl-check'><input type='checkbox' name='root' value='%s'%s> %s</label>"
                    % (escape(r["name"]), " checked" if r.get("subsonic", True) else "", escape(r["name"])) for r in roots)
    if up is not None:
        boxes += ("<label class='pl-check'><input type='checkbox' name='uploads'%s> Upload folders (each user sees only their own)</label>"
                  % (" checked" if music["uploads"] else ""))
    else:
        boxes += "<input type='hidden' name='uploads' value='1'>" if music["uploads"] else ""
    state = "" if music["on"] else ("<p class='pl-muted'>Subsonic is switched off (<code>subsonic = true</code> in <code>[server]</code> "
                                    "switches it on, with a restart). The ticks are kept for when it is on.</p>")
    note = ("<p class='pl-muted'>Music apps (Tempo, Symfonium, Ultrasonic, Android Auto through them) look only in the ticked libraries, "
            "and only where the user may open them. Leave out the libraries without music: every one that is ticked is searched for "
            "albums. The web site and the other apps are not affected.</p>")
    form = ("<form class='pl-admin-form' method='post' action='/libraries/subsonic'><fieldset class='pl-fieldset'>"
            "<legend>Folders available to Subsonic</legend>%s</fieldset>"
            "<button class='pl-btn pl-btn-primary' type='submit'>Save</button></form>" % boxes)
    return _box("Music apps (Subsonic)", state + form + note)


# ---- security ---------------------------------------------------------------------------------------------------------------
def debug_page(ctx: Ctx, always: bool, remaining: int, lines: list, flash: str = "") -> str:
    """Debug logging: switch it on for a while, read what the site was asked, download it with the diagnostics."""
    if always:
        state = _light("warn", "on all the time (debug = true in the config)") + " <span class='pl-muted'>&middot; remove that line and restart to stop it</span>"
        controls = ""
    elif remaining:
        state = _light("warn", "on, switches itself off in %s" % duration(remaining))
        controls = _post("/debug/on", {}, "Another 15 minutes") + " " + _post("/debug/off", {}, "Switch off")
    else:
        state = _light("off", "off")
        controls = _post("/debug/on", {}, "Switch on for 15 minutes")
    controls += " " + _post("/debug/clear", {}, "Clear the lines") if lines else ""
    note = ("<p class='pl-muted'>While it is on, every request to the site leaves one line here and in the log: the time, what was asked "
            "(the names of query parameters, never their values), the answer, who asked (address, what the proxy said, the app's name), "
            "and for a login what could be said about it: how long the name and password are, whether the name matches a user, why it was "
            "refused. <strong>Never recorded:</strong> passwords, keys, cookie values, query values, file contents. Nothing is written to disk, "
            "and a restart forgets the lines.</p>")
    rows = [[escape(t), escape(text)] for t, text in lines[:200]]
    table = _table(["Time", "Request"], rows, "Nothing recorded yet." if (always or remaining) else "Switch it on, try the thing that fails, then come back.")
    download = ("<p><a class='pl-btn' href='/debug/download'>Download diagnostics</a> <span class='pl-muted'>"
                "(version, settings summary and these lines, as one text file to send with a bug report)</span></p>")
    return page(ctx, "Debug", "debug", _box("Debug logging", "<p>%s</p><p>%s</p>%s" % (state, controls, note)) + download + _box("What the site was asked", table), flash)


def security_page(ctx: Ctx, locks: list, devices: list, sessions: dict, flash: str = "") -> str:
    lock_rows = []
    for r in locks:
        state = _light("warn", "locked for %s" % duration(r["locked_for"])) if r["locked_for"] else _light("ok", "not locked")
        lock_rows.append([escape(r["name"]), state, str(r["locks"]), str(r["recent_failures"]),
                          _post("/security/unlock", {"name": r["name"]}, "Clear")])
    locks_html = _box("Wrong passwords and locks", _table(
        ["Name", "State", "Locks so far", "Recent wrong passwords", ""], lock_rows,
        "No wrong passwords at the moment.", labels=True) + "<p class='pl-muted'>A name is locked after 5 wrong passwords from a device "
        "that has not signed in as that user before; each lock is longer than the last (5 min, 30 min, 3 h, 6 h). "
        "Known devices are not stopped by a lock. A restart also clears every lock.</p>")
    dev_rows = [[escape(d["username"]), escape(ago(d["first_seen"])), escape(ago(d["last_seen"])), escape(d["last_ip"] or "?"),
                 _post("/security/forget", {"id": d["id"]}, "Forget", "Forget this device? It will be treated like a stranger.")]
                for d in devices]
    dev_html = _box("Known devices (browsers that have signed in)", _table(
        ["User", "First seen", "Last seen", "Last address", ""], dev_rows, "No known devices yet.", labels=True, cls={3: "pl-split"}))
    names = sorted(set(sessions) | {d["username"] for d in devices})
    out_rows = [[escape(n), str(sessions.get(n, 0)),
                 _post("/security/signout", {"name": n}, "Sign out everywhere", "Sign %s out of every browser and forget their devices?" % n, True)]
                for n in names]
    out_html = _box("Sign a user out everywhere", _table(["User", "Active sessions", ""], out_rows, "Nobody is signed in.", labels=True) +
                    "<p class='pl-muted'>Removes every login session and known device of that user. Do this if a password may have "
                    "leaked, together with changing the password.</p>")
    return page(ctx, "Security", "security", locks_html + dev_html + out_html, flash)


# ---- users ------------------------------------------------------------------------------------------------------------------
def _roots_boxes(root_names: list, chosen: tuple) -> str:
    everything = "*" in chosen
    boxes = ("<label class='pl-check'><input type='checkbox' name='all'%s> All folders (also ones added later)</label>"
             % (" checked" if everything else ""))
    boxes += "".join("<label class='pl-check'><input type='checkbox' name='root' value='%s'%s> %s</label>"
                     % (escape(n), " checked" if n in chosen else "", escape(n)) for n in root_names)
    return "<fieldset class='pl-fieldset'><legend>Folders this user may open (none ticked = none)</legend>%s</fieldset>" % boxes


def roots_cell(roots: tuple) -> str:
    """The Folders column: 'all', the names, or a red 'none'."""
    if "*" in roots:
        return "all"
    return escape(", ".join(roots)) if roots else "<span class='pl-error'>none</span>"


def _flags(adult: bool, upload: bool, admin: bool, notes: bool = False, child: bool = False) -> str:
    return ("<label class='pl-check'><input type='checkbox' name='adult'%s> May see adult folders</label>"
            "<label class='pl-check'><input type='checkbox' name='upload'%s> Personal upload folder</label>"
            "<label class='pl-check'><input type='checkbox' name='notes'%s> May write shared notes (into libraries set to notes = \"edit\")</label>"
            "<label class='pl-check'><input type='checkbox' name='admin'%s> May use this admin page</label>"
            "<label class='pl-check'><input type='checkbox' name='child'%s> A child: Random mix and Shuffle also take from children's folders (<code>.kids</code>), never from adult folders</label>"
            % (" checked" if adult else "", " checked" if upload else "", " checked" if notes else "", " checked" if admin else "", " checked" if child else ""))


RIGHTS = (("Adult", "adult"), ("Uploads", "upload"), ("Notes", "notes"), ("Admin", "admin"), ("Child", "child"))    # one table column each; add a pair for a new right


def _key_form(name: str, has_key: bool) -> str:
    """The app key controls of one user: one key for reader apps, music apps, KOReader sync and WebDAV (read-only)."""
    state = ("A key is active." if has_key else "No key yet: apps cannot log in with a key as this user.")
    make = ("<form class='pl-admin-form' method='post' action='/users/appkey'><input type='hidden' name='name' value='%s'>"
            "<p class='pl-muted'>%s</p><button class='pl-btn' type='submit'>%s</button></form>"
            % (escape(name), escape(state), "Make a new key (the old one stops working)" if has_key else "Make a key"))
    return make + (_post("/users/appkey/revoke", {"name": name}, "Revoke the key", "Revoke the app key of %s? Apps using it stop working until they get a new one." % name, True) if has_key else "")


def _new_key_box(new_key: tuple, address: str) -> str:
    name, secret = new_key
    return _box("App key for %s" % name,
                "<p>Copy it now: it is shown only this once.</p><p><code class='pl-secret'>%s</code></p>"
                "<p class='pl-muted'>Use it as the <b>password</b>, with the user name <code>%s</code>, in reader apps (OPDS: PocketBook, "
                "Moon+ ...), music apps (Subsonic: Symfonium, Tempo ...; the server address is <code>%s</code>), KOReader's progress sync "
                "(the address ends in /kosync) and WebDAV. A key can only read: no uploads, no changes, no admin page. Subsonic apps that "
                "support API keys can use it as the key without a user name.</p>"
                "<p class='pl-muted'><b>A reader app that cannot log in</b> (the PocketBook Android app does not send the login to this server): put the "
                "key in the catalogue address and leave the login boxes empty: <code>%s/k/%s/opds</code>. For use away from home, replace "
                "<code>%s</code> with your public address (the one with https). Anyone who has that address can read what this user may read, so "
                "keep it private; revoking the key ends it.</p>"
                "<p class='pl-muted'><b>A Kobo's own reader</b> (Kobo sync, <code>kobo = true</code>): in <code>.kobo/Kobo/Kobo eReader.conf</code> "
                "set <code>api_endpoint=%s/kobo/%s</code>. The same care applies: the key is in the address.</p>"
                % (escape(secret), escape(name), escape(address), escape(address), escape(secret), escape(address), escape(address), escape(secret)))


def _server_users_box(server_users: dict, link_keys: dict, root_names: list, copying: dict) -> str:
    """One row per server user: its folders and rights, the first characters of its key, when it was last used, Make an invite, Revoke and
    Remove. A key is shown only that way, never in full. An own server also has the button that opens a copy of the users for ten minutes
    (copying: when each open one ends). Below: the form that adds one."""
    rows = []
    for name, s in server_users.items():
        invite = _post("/users/server/invite", {"name": name}, "Make an invite")
        remove = _post("/users/server/remove", {"name": name}, "Remove",
                       "Remove the server user %s? Its entry in config.toml, its key and its invite are deleted. That server can no longer read from this one." % name, True)
        folders = roots_cell(s.roots) + "".join(" <span class='pl-muted'>&middot; %s</span>" % word for word, on in (("adult", s.adult), ("video", s.video)) if on)
        own = ("<form class='pl-admin-form' method='post' action='/users/server/trusted'><input type='hidden' name='name' value='%s'>"
               "<label class='pl-check'><input type='checkbox' name='trusted'%s> One of my own servers: it may say who is reading</label>"
               "<button class='pl-btn pl-btn-small' type='submit'>Save</button></form>" % (escape(name), " checked" if s.trusted else ""))
        if s.trusted:
            until = copying.get(name)
            own += (_post("/users/server/copy", {"name": name}, "Open a copy of the users for %d minutes" % (StateDB.LINK_COPY_SECONDS // 60))
                    + (" <span class='pl-muted'>open until %s</span>" % time.strftime("%H:%M", time.localtime(until)) if until else ""))
        if name in link_keys:
            prefix, made, seen = link_keys[name]
            key = "<code>%s&hellip;</code> <span class='pl-muted'>made %s</span>" % (escape(prefix), escape(ago(made)))
            rows.append([USER_ICON + escape(name), folders, own, key, escape(ago(seen)) if seen else "never",
                         invite + _post("/users/server/revoke", {"name": name}, "Revoke",
                                        "Revoke the key of %s? That server can no longer read from this one." % name, True) + remove])
        else:
            rows.append([USER_ICON + escape(name), folders, own, "<span class='pl-muted'>no key yet</span>", "never", invite + remove])
    table = _table(["Server user", "Folders", "Own server", "Key", "Last seen", ""], rows, "No server users.", labels=True)
    add = ("<form class='pl-admin-form' method='post' action='/users/server/add'>"
           "<label class='pl-field'><span>Name of the server user (letters, digits, - and _; not the name of a user)</span>"
           "<input type='text' name='name' autocapitalize='off' required></label>%s"
           "<label class='pl-check'><input type='checkbox' name='adult'> May be sent adult folders</label>"
           "<label class='pl-check'><input type='checkbox' name='video'> May be sent video files</label>"
           "<label class='pl-check'><input type='checkbox' name='trusted'> One of my own servers: it may say who is reading</label>"
           "<button class='pl-btn pl-btn-primary' type='submit'>Add server user</button></form>" % _roots_boxes(root_names, ()))
    note = ("<p class='pl-muted'>A server user is another Pluteus server that reads folders from this one. It has no password and cannot sign "
            "in to the site or to this page: it has only a read-only key. Only a fingerprint of a key is kept here, so a key cannot be shown "
            "again; to cut a server off, revoke its key. Adding one writes a <code>[[server_users]]</code> entry into <code>config.toml</code> "
            "and it is in force at once. To change the folders or rights of an existing server user, edit its entry in that file (or remove "
            "it and add it again).</p><p class='pl-muted'><b>One of my own servers</b> is for a server you run yourself: it may then say which "
            "of this server's users is reading, and reads as that user, limited by what you gave this server user as well (the folders both "
            "allow, adult only when both have it). Administrators read as ordinary users, so a folder for administrators only (<code>.private</code>) "
            "stays closed unless the file names that user. The other server may also save that user's reading place in a book the user may "
            "open here, under the user's name; it can write nothing else. Both servers must agree: this tick here, and the tick "
            "&ldquo;tell it who is reading&rdquo; on the other server. Leave it off for a friend's server: it then reads as the one guest.</p>"
            "<p class='pl-muted'><b>Open a copy of the users</b> (own servers only) lets that server fetch this server's users: their names, "
            "folders, rights (never admin) and <b>password hashes</b>, so its administrator can import them there. It closes by itself after "
            "%d minutes. A hash is not a password, but anyone who gets it can try to guess the password offline, so open it only when you are "
            "about to import, and not for a server you do not run yourself.</p>"
            "<p class='pl-muted'><b>Make an invite</b> and paste it on the other server (Linked servers, below). "
            "It works once and for %d minutes; the two servers then swap the key themselves, so nobody copies it. A key this server user "
            "already has stops working when the new one is made.</p>" % (StateDB.LINK_COPY_SECONDS // 60, StateDB.LINK_INVITE_SECONDS // 60))
    return _box("Server users", table + add + note)


def _new_invite_box(name: str, invite: str) -> str:
    return _box("Invite for %s" % name,
                "<p>Paste this on the other server, under <b>Linked servers</b> on its Users page. It is shown only this once.</p>"
                "<p><code class='pl-secret'>%s</code></p>"
                "<p class='pl-muted'>It works once and for %d minutes. The address in it is the one this page was opened with: if the other "
                "server reaches this one by another name (a public address, which must be https), change that part before pasting. "
                "Anyone who gets the invite within that time can link as %s, so give it only to the other server's administrator.</p>"
                % (escape(invite), StateDB.LINK_INVITE_SECONDS // 60, escape(name)))


def _seen_by(name: str, usernames: list, seen: set) -> str:
    """The ticks that say who sees a linked server's folders (nobody until ticked) and the button that saves them."""
    boxes = "<label class='pl-check'><input type='checkbox' name='everyone'%s> Everyone</label>" % (" checked" if StateDB.EVERYONE in seen else "")
    boxes += "".join("<label class='pl-check'><input type='checkbox' name='user' value='%s'%s> %s</label>"
                     % (escape(u), " checked" if u in seen else "", escape(u)) for u in usernames)
    return ("<form class='pl-admin-form' method='post' action='/users/linked/seen'><input type='hidden' name='name' value='%s'>%s"
            "<button class='pl-btn pl-btn-small' type='submit'>Save</button></form>" % (escape(name), boxes))


def _tell_who(name: str, on: bool) -> str:
    """The tick that makes this server tell a linked server which of its users is reading, and its Save button."""
    return ("<form class='pl-admin-form' method='post' action='/users/linked/trust'><input type='hidden' name='name' value='%s'>"
            "<label class='pl-check'><input type='checkbox' name='trusted'%s> One of my own servers: tell it who is reading</label>"
            "<button class='pl-btn pl-btn-small' type='submit'>Save</button></form>" % (escape(name), " checked" if on else ""))


def _linked_servers_box(linked: dict, usernames: list, seen: dict, trusted: set) -> str:
    """The servers this one is linked to: their address, when they were linked, who sees them and whether they are told who is reading. The key
    that was swapped is never shown."""
    rows = [[escape(name), "<code>%s</code>" % escape(address), escape(ago(made)), _seen_by(name, usernames, seen.get(name, set())), _tell_who(name, name in trusted),
             (_post("/users/linked/import", {"name": name}, "Import users") if name in trusted else "")
             + _post("/users/linked/remove", {"name": name}, "Remove", "Remove %s? Its key and the reading places in its books are deleted here." % name, True)]
            for name, (address, made) in linked.items()]
    table = _table(["Name", "Address", "Linked", "Seen by", "Own server", ""], rows, "No linked servers.", labels=True)
    paste = ("<form class='pl-admin-form' method='post' action='/users/linked'>"
             "<label class='pl-field'><span>Invite (starts with pluteus-link:)</span><input type='text' name='invite' autocomplete='off' required></label>"
             "<label class='pl-field'><span>Name here (the other server's host name if you leave it empty)</span>"
             "<input type='text' name='name' autocapitalize='off'></label>"
             "<button class='pl-btn pl-btn-primary' type='submit'>Paste an invite</button></form>")
    note = ("<p class='pl-muted'>A linked server is another Pluteus server whose folders this one can show. The key it gave this server is kept "
            "sealed (with the key in <code>relay.key</code> in the data folder, or <code>relay_key</code>: keep it with your backups) and is "
            "never shown. Tick under <b>Seen by</b> who may open that server's folders from the home page: nobody can until you do, and "
            "anyone not ticked gets &ldquo;not found&rdquo;. Everyone who is ticked reads as one guest of that server, unless the link is "
            "one of your own: tick <b>Own server</b> to tell it which of this server's users is reading. That server must have marked the "
            "link as its own too (on its Users page); until it has, its pages here say so and show nothing. Each user then reads there "
            "as the user of the same name: that user must exist there, and only what both the link and that user may open is shown. "
            "The place a user saves in a book of that server also goes to it, under the user's name (a place it could not take is sent "
            "again soon after it answers; places saved here before the tick go over when each book is next opened). "
            "Someone who signed in nowhere (<code>anonymous_user</code>) is never named. Linking again with a new invite starts with the tick off.</p>"
            "<p class='pl-muted'><b>Import users</b> (own servers only) copies chosen users of that server here once, with the same password. "
            "It works only while an administrator there has opened a copy for this link (its Users page, ten minutes).</p>")
    return _box("Linked servers", table + paste + note)


def import_page(ctx: Ctx, name: str, rows: list, unusable: int) -> str:
    """What a linked server offers to copy and what importing each user would do here (cards 101A-105A), with a tick for each new one. The hashes
    never reach this page: the save fetches the users again from the other server."""
    def line(r: dict) -> list:
        if r["exists"]:
            return [USER_ICON + escape(r["name"]), "", "", "<span class='pl-muted'>already a user here: left as it is</span>"]
        rights = ", ".join(word for word, on in (("adult", r["adult"]), ("uploads", r["upload"]), ("notes", r["notes"]), ("child", r["child"])) if on)
        return ["<label class='pl-check'><input type='checkbox' name='user' value='%s' checked> %s</label>" % (escape(r["name"]), USER_ICON + escape(r["name"])),
                roots_cell(r["roots"]), escape(", ".join(r["dropped"])) or "&ndash;", escape(rights) or "&ndash;"]
    table = _table(["User", "Folders here", "Left out: no folder of that name here", "Rights"], [line(r) for r in rows], "%s offers no users." % name, labels=True)
    form = ("<form class='pl-admin-form' method='post' action='/users/linked/import/save'><input type='hidden' name='name' value='%s'>%s%s</form>"
            % (escape(name), table, "<button class='pl-btn pl-btn-primary' type='submit'>Import the ticked users</button>" if any(not r["exists"] for r in rows) else ""))
    notes = ("<p class='pl-muted'>An imported user signs in here with the password the user has on %s; a password changed later on one server is not "
             "changed on the other. Folders are matched by name. Adult, uploads, notes and child come along, admin never (give it on the Users page), and so "
             "do not app keys: the user makes new ones. A name that is already a user here is left as it is.%s</p>"
             % (escape(name), " %d entr%s from %s could not be used and %s left out." % (unusable, "y" if unusable == 1 else "ies", escape(name), "is" if unusable == 1 else "are")
                if unusable else ""))
    return page(ctx, "Import users from " + name, "users", form + notes + "<p><a href='/users'>Back to Users</a></p>")


def import_done_page(ctx: Ctx, name: str, imported: list, skipped: list, failed: list) -> str:
    """What an import did: the users added (and the folders left out for each), the ones that were already here, and the ones that could not be added."""
    def names(items: list) -> str:
        return ", ".join(escape(i) for i in items)
    out = ["<p>Imported from %s: %s.</p>" % (escape(name), names([n + (" (left out: %s)" % ", ".join(d) if d else "") for n, d in imported]) or "nobody")]
    if skipped:
        out.append("<p>Already users here, left as they were: %s.</p>" % names(skipped))
    if failed:
        out.append("<p class='pl-error'>Not imported: %s.</p>" % names(["%s (%s)" % (n, why) for n, why in failed]))
    return page(ctx, "Import users from " + name, "users", "".join(out) + "<p><a href='/users'>Back to Users</a></p>")


def users_page(ctx: Ctx, users: list, root_names: list, me: str, flash: str = "", error: str = "",
               can_edit: bool = True, keys: dict | None = None, new_key: tuple | None = None,
               address: str = "", server_users: dict | None = None, link_keys: dict | None = None,
               invite: tuple | None = None, linked: dict | None = None, linked_seen: dict | None = None, linked_trusted: set | None = None,
               link_copies: dict | None = None) -> str:
    if not can_edit:
        return page(ctx, "Users", "users", "<p>This server was started without a configuration file, so users cannot be "
                    "changed here.</p>", flash, error)
    rows = []
    for u in users:
        rights = [_light("ok", "yes") if getattr(u, attr) else _light("off", "no") for _, attr in RIGHTS]
        edit = ("<details><summary>Edit</summary>"
                "<form class='pl-admin-form' method='post' action='/users/password'><input type='hidden' name='name' value='%s'>"
                "<label class='pl-field'><span>New password (at least 8 characters)</span><input type='password' name='password' "
                "autocomplete='new-password' required></label><label class='pl-field'><span>Again</span>"
                "<input type='password' name='again' autocomplete='new-password' required></label>"
                "<button class='pl-btn' type='submit'>Change password</button></form>"
                "<form class='pl-admin-form' method='post' action='/users/access'><input type='hidden' name='name' value='%s'>%s%s"
                "<button class='pl-btn' type='submit'>Save access</button></form>%s</details>"
                % (escape(u.name), escape(u.name), _roots_boxes(root_names, u.roots), _flags(u.adult, u.upload, u.admin, u.notes, u.child),
                   _key_form(u.name, u.name in (keys or {})) +
                   ("" if u.name == me else _post("/users/remove", {"name": u.name}, "Remove user",
                                                  "Remove %s? Their reading progress, bookmarks, lists, settings and app key are deleted, and you cannot get "
                                                  "them back. Their upload folder stays on the server: a new user with the same name gets it." % u.name, True))))
        rows.append([USER_ICON + escape(u.name) + (" <span class='pl-muted'>(you)</span>" if u.name == me else ""),
                     roots_cell(u.roots)] + rights + [edit])
    table = _table(["User", "Folders"] + [label for label, _ in RIGHTS] + [""], rows, "No users.", labels=True,
                   cls={1: "pl-rule", **{2 + i: "pl-half" for i in range(len(RIGHTS))}})
    add = ("<form class='pl-admin-form' method='post' action='/users/add'>"
           "<label class='pl-field'><span>User name</span><input type='text' name='name' autocapitalize='off' required></label>"
           "<label class='pl-field'><span>Password (at least 8 characters)</span><input type='password' name='password' "
           "autocomplete='new-password' required></label><label class='pl-field'><span>Again</span>"
           "<input type='password' name='again' autocomplete='new-password' required></label>%s%s"
           "<button class='pl-btn pl-btn-primary' type='submit'>Add user</button></form>"
           % (_roots_boxes(root_names, ()), _flags(False, True, False)))
    note = ("<p class='pl-muted'>Changes reach the running server within a few seconds. Settings other than users live in "
            "<code>config.toml</code> and need a restart.</p>")
    shown = (_new_key_box(new_key, address) if new_key else "") + (_new_invite_box(*invite) if invite else "")
    return page(ctx, "Users", "users", shown + _box("Users", table + note) + _box("Add a user", add)
                + _server_users_box(server_users or {}, link_keys or {}, root_names, link_copies or {})
                + _linked_servers_box(linked or {}, [u.name for u in users], linked_seen or {}, linked_trusted or set()), flash, error)
