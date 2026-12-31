"""Command line: serve, check-config, hash-password, user list/add/set/remove, admin (window)."""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from . import __version__, useredit
from .auth import MIN_PASSWORD, hash_password
from .config import ConfigError, load_config, users_without_folders


ATTEMPTS = 3


def _read_password(from_stdin: bool, who: str) -> str:
    if from_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
        if len(pw) < MIN_PASSWORD:
            raise useredit.EditError("password must be at least %d characters" % MIN_PASSWORD)
        return pw
    # Interactive: say the rule BEFORE the user types, refuse a too-short password at once (before asking for it a
    # second time) and let them try again instead of starting the whole command over.
    print("The password must be at least %d characters." % MIN_PASSWORD)
    for attempt in range(ATTEMPTS):
        last = attempt == ATTEMPTS - 1
        pw = getpass.getpass("Password for %s (at least %d characters): " % (who, MIN_PASSWORD))
        if len(pw) < MIN_PASSWORD:
            if last:
                raise useredit.EditError("password must be at least %d characters" % MIN_PASSWORD)
            print("Too short: %d characters, at least %d are needed. Try again." % (len(pw), MIN_PASSWORD))
            continue
        if pw != getpass.getpass("Again: "):
            if last:
                raise useredit.EditError("the two entries differ")
            print("The two entries differ. Try again.")
            continue
        return pw
    raise useredit.EditError("no valid password entered")


def _split_roots(value: str) -> list:
    return [r.strip() for r in value.split(",") if r.strip()]


def _user_command(a) -> int:
    if a.user_cmd == "list":
        cfg = load_config(a.config, check_roots=False)
        print("%-20s %-8s %-8s %-8s %s" % ("user", "adult", "upload", "admin", "roots"))
        for u in cfg.users.values():
            print("%-20s %-8s %-8s %-8s %s" % (u.name, "yes" if u.adult else "no", "yes" if u.upload else "no",
                                               "yes" if u.admin else "no", "(all)" if "*" in u.roots else (", ".join(u.roots) or "(none)")))
        return 0
    if a.user_cmd == "add":
        pw = _read_password(a.password_stdin, a.name)
        roots = ["*"] if a.all_roots else _split_roots(a.roots or "")
        useredit.add_user(a.config, a.name, hash_password(pw), roots, a.adult, not a.no_upload, a.admin)
        print("Added user %s." % a.name)
        if not roots:
            print("Note: %s may open no folders yet. Give some with: user set %s --roots NAME[,NAME] (or --all-roots)." % (a.name, a.name))
    elif a.user_cmd == "set":
        if not (a.password or a.password_stdin or a.roots is not None or a.all_roots
                or a.adult or a.no_adult or a.upload or a.no_upload or a.admin or a.no_admin):
            raise useredit.EditError("nothing to change: give --password, --roots, --all-roots, --adult, --no-adult, "
                                     "--upload, --no-upload, --admin or --no-admin")
        pw_hash = hash_password(_read_password(a.password_stdin, a.name)) if (a.password or a.password_stdin) else None
        roots = useredit.UNSET
        if a.all_roots:
            roots = ["*"]
        elif a.roots is not None:
            roots = _split_roots(a.roots)
        useredit.set_user(a.config, a.name, password_hash=pw_hash, roots=roots,
                          adult=True if a.adult else (False if a.no_adult else None),
                          upload=True if a.upload else (False if a.no_upload else None),
                          admin=True if a.admin else (False if a.no_admin else None))
        print("Updated user %s." % a.name)
    elif a.user_cmd == "remove":
        if not a.yes and input("Remove user %s? The server deletes their reading progress, bookmarks, lists, settings and app key, "
                                 "and you cannot get them back. Their upload folder stays. [y/N] " % a.name).strip().lower() != "y":
            print("Cancelled.")
            return 1
        useredit.remove_user(a.config, a.name)
        print("Removed user %s." % a.name)
    print("Saved (previous file kept as %s.bak). A running server picks up user changes within a few seconds." % a.config)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pluteus", description="Filesystem-first book and comic server.")
    ap.add_argument("--version", action="version", version="pluteus " + __version__)
    sub = ap.add_subparsers(dest="cmd")                # no command = start (the downloaded programs: double-click)
    start = sub.add_parser("start", help="start with the settings in your own settings folder (asks the first time); the default")
    start.add_argument("--config", default="", help="use this config.toml instead of the default one")
    serve = sub.add_parser("serve", help="run the server")
    serve.add_argument("--config", required=True, help="path to config.toml")
    share = sub.add_parser("share", help="quick share: serve folders on this network at once, no config file, with a QR code")
    share.add_argument("folders", nargs="*", help="the folders to share (default: the current folder)")
    share.add_argument("--private", action="store_true", help="only people who scan the QR code or get the link can open it")
    share.add_argument("--upload", nargs="?", const="", default=None, metavar="DIR",
                       help="let guests upload into DIR (default: ~/Pluteus uploads); implies --private")
    share.add_argument("--port", type=int, default=8080, help="first port to try (default 8080)")
    share.add_argument("--host", default="0.0.0.0", help="address to listen on (default: every network interface)")
    share.add_argument("--address", default="", help="the address to show in the link and QR code (default: this computer's address on the network)")
    share.add_argument("--no-qr", action="store_true", help="do not draw the QR code")
    check = sub.add_parser("check-config", help="validate a config file and exit")
    check.add_argument("--config", required=True)
    sub.add_parser("hash-password", help="print a password hash (for editing config.toml by hand)")
    sup = sub.add_parser("supervise", help="run the server and start it again whenever it exits (for a scheduled task)")
    sup.add_argument("--config", required=True)
    sup.add_argument("--log", required=True, help="file the server's output is appended to")
    sup.add_argument("--delay", type=float, default=10.0, help="seconds to wait before starting it again")
    tray = sub.add_parser("tray", help="Windows: run in the tray by the clock (what the installed Pluteus does)")
    tray.add_argument("--config", default="", help="use this config.toml instead of the one in your settings folder")
    tray.add_argument("--autostart", action="store_true", help="started at logon: no balloon")
    tray.add_argument("--quit", action="store_true", help="ask a running tray to quit, and exit")
    admin = sub.add_parser("admin", help="open the admin window (users and config file)")
    admin.add_argument("--config", help="path to config.toml (default: the one used last time)")

    user = sub.add_parser("user", help="manage users in config.toml")
    usub = user.add_subparsers(dest="user_cmd", required=True)
    u_list = usub.add_parser("list", help="show the users")
    u_add = usub.add_parser("add", help="add a user")
    u_set = usub.add_parser("set", help="change a user")
    u_rm = usub.add_parser("remove", help="remove a user")
    for p in (u_list, u_add, u_set, u_rm):
        p.add_argument("--config", required=True, help="path to config.toml")
    for p in (u_add, u_set, u_rm):
        p.add_argument("name")
    for p in (u_add, u_set):
        p.add_argument("--password-stdin", action="store_true", help="read the password from stdin (scripts)")
        p.add_argument("--roots", help="comma-separated roots this user may open (default: none)")
    u_add.add_argument("--all-roots", action="store_true", help="the user may open every root, also ones added later")
    u_add.add_argument("--adult", action="store_true", help="may see folders carrying the adult marker")
    u_add.add_argument("--no-upload", action="store_true", help="no personal upload folder for this user")
    u_add.add_argument("--admin", action="store_true", help="may sign in to the admin page (admin_port)")
    u_set.add_argument("--password", action="store_true", help="prompt for a new password")
    u_set.add_argument("--all-roots", action="store_true", help="the user may open every root, also ones added later")
    u_set.add_argument("--adult", action="store_true")
    u_set.add_argument("--no-adult", action="store_true")
    u_set.add_argument("--upload", action="store_true", help="give the user a personal upload folder (the default)")
    u_set.add_argument("--no-upload", action="store_true", help="no personal upload folder for this user")
    u_set.add_argument("--admin", action="store_true", help="may sign in to the admin page (admin_port)")
    u_set.add_argument("--no-admin", action="store_true", help="may not sign in to the admin page")
    u_rm.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    a = ap.parse_args(argv)

    if a.cmd == "supervise":
        from .supervise import run as supervise
        return supervise(a.config, a.log, a.delay)
    if a.cmd == "tray":
        from .tray import main as tray_main
        return tray_main((["--config", a.config] if a.config else []) + (["--autostart"] if a.autostart else [])
                         + (["--quit"] if a.quit else []))
    if a.cmd == "admin":
        try:
            from .admin_gui import main as admin_main
        except ImportError:                              # the packaged program leaves out tkinter
            print("The admin window is not part of this build. Use the web admin page (admin_port) or the `user` commands.",
                  file=sys.stderr)
            return 2
        return admin_main(["--config", a.config] if a.config else [])
    if a.cmd == "hash-password":
        try:
            print(hash_password(_read_password(False, "the new hash")))
        except useredit.EditError as e:
            print("Error:", e, file=sys.stderr)
            return 1
        return 0
    if a.cmd in (None, "start"):
        from .firstrun import start as start_default
        return start_default(getattr(a, "config", "") or None, _run_server)
    if a.cmd == "share":
        from .share import run as run_share
        return run_share(a.folders, private=a.private, upload=a.upload, port=a.port, host=a.host, show_qr=not a.no_qr, address=a.address)
    try:
        if a.cmd == "user":
            return _user_command(a)
        # check-config insists every root exists; serve only warns, so a share that is offline at boot (the usual
        # case after a power cut) does not turn into a restart loop: its folders answer 503 until it is back.
        cfg = load_config(a.config, check_roots=a.cmd == "check-config")
    except (ConfigError, useredit.EditError) as e:
        print("Error:", e, file=sys.stderr)
        return 2
    for name in users_without_folders(cfg):
        print("Warning: user %r may open no folders (no roots list). Give some with roots = [\"books\"], or every root "
              "with roots = [\"*\"]." % name, file=sys.stderr)
    if a.cmd == "check-config":
        print("OK: %d root(s), %d user(s)" % (len(cfg.roots), len(cfg.users)))
        return 0
    return _run_server(cfg, a.config)


def _run_server(cfg, config_path, on_admin=None) -> int:
    """Run the server (and the admin page when admin_port is set) until Ctrl+C. `on_admin()` is called once the admin page
    really listens (first run opens the browser on it then), and not at all when it could not start."""
    from .fs import longpath
    for root in cfg.roots.values():
        if not os.path.isdir(longpath(root.path)):
            print("Warning: root %r (%s) is not reachable right now" % (root.name, root.path), file=sys.stderr)
    import uvicorn

    from . import adminapp
    from . import app as appmod
    from .dbutil import DatabaseUnusable
    try:
        app = appmod.create_app(cfg, config_path=config_path)
    except DatabaseUnusable as e:                       # locked, disk full ...: the file is intact and was left alone
        print("Error: %s" % e, file=sys.stderr)
        return 2
    admin = None
    if cfg.admin_port:                                  # the admin page: its own port, for the local network only
        admin = adminapp.start_admin_server(app)
        if admin.started:
            print("Admin page on http://%s:%d/ (local network only: never route or forward this port)"
                  % (cfg.admin_host, cfg.admin_port), file=sys.stderr)
            if on_admin:
                on_admin()
        else:                                           # the main site still starts: it does not depend on the admin page
            print("Error: %s. The site itself starts; there is no admin page until this is solved." % admin.problem, file=sys.stderr)
    try:
        import logging
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        logging.getLogger("pluteus.access").addHandler(handler)
        logging.getLogger("pluteus.access").setLevel(logging.INFO)
        # a music app names every song of a playlist in the address of one call: about 150 characters each, and the standard limit is 16 KB
        limits = {"h11_max_incomplete_event_size": 256 * 1024} if cfg.subsonic else {}
        uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info", access_log=False, **limits)
    finally:
        if admin:
            admin.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
