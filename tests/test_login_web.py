"""The browser side: login page, sessions, redirects, CSRF, throttling, themes, settings, security headers."""
import dataclasses
import os
from urllib.parse import urlencode

import pytest
from conftest import basic
from starlette.testclient import TestClient

from pluteus.app import create_app
from pluteus.auth import hash_password
from pluteus.config import User

HTML = {"accept": "text/html,application/xhtml+xml"}
FORM = {"content-type": "application/x-www-form-urlencoded"}
BOOK = "/dl/books/Lescroart%2C%20John%20T./Il%20Tredicesimo%20Giurato.epub"


def post(client, url, data, origin="http://testserver", **headers):
    h = dict(FORM, **headers)
    if origin:
        h["origin"] = origin
    return client.post(url, content=urlencode(data), headers=h)


def no_login_cookies(r) -> bool:
    """A refused login hands out no session or device cookie (only the login form's token for the next try)."""
    return not any(h.startswith(("pluteus_session=", "pluteus_device=")) for h in r.headers.get_list("set-cookie"))


def login(client, user="alice", pw="pw-alice", next_url=""):
    return post(client, "/login", {"username": user, "password": pw, "next": next_url})


def make(cfg, tmp_path, **changes):
    themes = tmp_path / "themes" / "ocean"
    themes.mkdir(parents=True, exist_ok=True)
    (themes / "theme.css").write_text(":root { --pl-accent: #0088cc; }", encoding="utf-8")
    cfg = dataclasses.replace(cfg, data_dir=str(tmp_path / "data"), themes_dir=str(tmp_path / "themes"), **changes)
    app = create_app(cfg)
    return TestClient(app, follow_redirects=False), app


@pytest.fixture
def web(cfg, tmp_path):
    return make(cfg, tmp_path)


# ---- the login page, assets and headers ---------------------------------------------------------------
def test_login_page_and_security_headers(web):
    client, _ = web
    r = client.get("/login")
    assert r.status_code == 200 and "Sign in" in r.text and "name='password'" in r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "SAMEORIGIN"
    assert "/static/base.css" in r.text and "/theme/default/theme.css" in r.text
    assert client.get("/healthz").headers["x-frame-options"] == "SAMEORIGIN"       # on every response


def test_the_site_settings_and_the_reading_settings_have_different_icons(web):
    """The bar's Settings (a hex nut) must not look like the ebook reader's Reading settings (sliders): they open different things."""
    client, _ = web
    login(client)
    home = client.get("/", headers=dict(HTML, **{"sec-fetch-dest": "iframe"})).text
    bar = home[home.index("title='Settings'"):][:200]
    assert "pl-i-prefs" in bar and "pl-i-settings" not in bar
    reader = client.get("/read/books/Good%20Author/Real%20Book.epub", headers=HTML).text
    assert "pl-i-settings" in reader[reader.index("Reading settings") - 300:][:400]
    css = client.get("/theme/default/theme.css").text
    assert ".pl-i-prefs" in css and "icons/prefs.svg" in css
    assert client.get("/theme/_/icons/prefs.svg").status_code == 200


def test_static_and_theme_assets_are_public_uncached_and_safe(web):
    client, _ = web
    css = client.get("/static/base.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert css.headers["cache-control"] == "no-cache"
    assert "Sepia" in client.get("/theme/sepia/theme.css").text
    icon = client.get("/theme/sepia/icons/next.svg")                                # sepia has none: default's is used
    assert icon.status_code == 200 and "svg" in icon.headers["content-type"]
    for bad in ("/static/%2e%2e/app.py", "/static/themes/default/theme.css", "/static/nothing.css",
                "/theme/default/%2e%2e/%2e%2e/app.py", "/theme/default/icons/", "/theme/default/theme.txt",
                "/theme/..%5Cx/theme.css", "/static/%5Capp.py"):
        assert client.get(bad).status_code == 404, bad


def test_themes_can_be_edited_and_reloaded_without_a_restart(web, tmp_path):
    client, _ = web
    first = client.get("/theme/ocean/theme.css")
    assert "#0088cc" in first.text and first.headers["etag"]
    assert client.get("/theme/ocean/theme.css", headers={"if-none-match": first.headers["etag"]}).status_code == 304
    path = tmp_path / "themes" / "ocean" / "theme.css"
    path.write_text(":root { --pl-accent: #ff00aa; /* edited */ }", encoding="utf-8")
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    second = client.get("/theme/ocean/theme.css", headers={"if-none-match": first.headers["etag"]})
    assert second.status_code == 200 and "#ff00aa" in second.text


def test_the_underscore_alias_serves_the_users_own_theme_with_fallback(web, tmp_path):
    client, app = web
    icons = tmp_path / "themes" / "ocean" / "icons"
    icons.mkdir()
    (icons / "next.svg").write_text("<svg>ocean-next</svg>", encoding="utf-8")
    assert "ocean-next" not in client.get("/theme/_/icons/next.svg").text            # signed out: the server theme
    login(client)
    post(client, "/settings", {"theme": "ocean"})
    mine = client.get("/theme/_/icons/next.svg")
    assert "ocean-next" in mine.text and mine.headers["vary"] == "Cookie"           # per-user answer, so Vary
    assert client.get("/theme/_/icons/prev.svg").status_code == 200                  # not overridden: default's file
    assert "vary" not in client.get("/theme/ocean/icons/next.svg").headers           # a named theme is the same for all
    other = TestClient(app, follow_redirects=False)
    login(other, "bob", "pw-bob")
    assert "ocean-next" not in other.get("/theme/_/icons/next.svg").text             # bob has the default theme
    assert client.get("/theme/_/../../app.py").status_code == 404


def test_icon_rules_never_hide_a_url_inside_a_css_variable():
    # Browsers resolve a relative url() in a custom property against the file that USES the variable,
    # not the one that defines it: the icons were all 404 until the rules carried their own URLs.
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "pluteus" / "static"
    default_css = (root / "themes" / "default" / "theme.css").read_text(encoding="utf-8")
    assert "--pl-icon" not in default_css and "url(../_/icons/next.svg)" in default_css
    for css in root.rglob("*.css"):
        text = css.read_text(encoding="utf-8")
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(("/*", "*", "Do not")))
        assert "--pl-icon:" not in code, css


def test_scheme_toggle_script_and_favicon(web):
    client, _ = web
    js = client.get("/static/scheme.js")
    assert js.status_code == 200 and "data-scheme" in js.text and "localStorage" in js.text
    page = client.get("/login").text
    assert "pl-scheme" in page and "rel='icon'" in page
    assert "scheme.js' defer" not in page and "<script src='/static/scheme.js'></script>" in page   # runs before first paint
    assert page.index("scheme.js") < page.index("<body")


def test_the_book_icon_is_served_as_favicon_home_screen_icon_and_manifest(web):
    import json
    client, _ = web
    page = client.get("/login").text
    for href in ("/static/icon/favicon.ico", "/static/icon/favicon-32.png", "/static/icon/apple-touch-icon.png",
                 "/manifest.webmanifest"):
        assert "href='%s'" % href in page, href
    png, ico = b"\x89PNG\r\n\x1a\n", b"\x00\x00\x01\x00"
    for url, magic in (("/static/icon/icon-512.png", png), ("/static/icon/icon-192.png", png),
                       ("/static/icon/apple-touch-icon.png", png), ("/static/icon/favicon-32.png", png),
                       ("/static/icon/favicon-16.png", png), ("/static/icon/favicon.ico", ico), ("/favicon.ico", ico)):
        r = client.get(url)
        assert r.status_code == 200 and r.content.startswith(magic), url
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = json.loads(manifest.text)
    assert data["name"] == "pluteus" and {i["sizes"] for i in data["icons"]} == {"192x192", "512x512"}
    from PIL import Image
    import io
    assert Image.open(io.BytesIO(client.get("/static/icon/icon-512.png").content)).size == (512, 512)
    assert "icon-512.png" in client.get("/theme/default/theme.css").text                   # the login-card logo


def test_all_built_in_themes_are_selectable(web):
    client, _ = web
    login(client)
    options = client.get("/settings", headers=HTML).text
    for name in ("default", "night", "northernlights", "ocean", "sepia"):
        assert "<option value='%s'" % name in options
        assert client.get("/theme/%s/theme.css" % name).status_code == 200
    css = client.get("/theme/northernlights/theme.css").text
    assert "backdrop-filter" in css and 'data-scheme="light"' in css


# ---- redirects versus reader-app challenges ------------------------------------------------------------------
def test_browsers_are_redirected_to_login_but_apps_get_a_challenge(web):
    client, _ = web
    r = client.get("/browse/comics?page=2", headers=HTML)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=%2Fbrowse%2Fcomics%3Fpage%3D2"
    assert client.get("/", headers=HTML).headers["location"] == "/login?next=%2F"
    r = client.get("/browse/comics")                                                 # no html Accept: a script or app
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
    r = client.get("/opds", headers=HTML)                                            # OPDS never redirects
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")


# ---- logging in ---------------------------------------------------------------------------------------------------
def test_login_sets_a_safe_cookie_and_opens_the_site(web):
    client, _ = web
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("pluteus_session=") and "HttpOnly" in cookie and "Path=/" in cookie
    assert "SameSite=lax" in cookie and "Max-Age=2592000" in cookie and "Secure" not in cookie
    page = client.get("/", headers=HTML)
    assert page.status_code == 200 and "Sign out" in page.text and "(alice)" in page.text and "comics" in page.text
    assert client.get("/opds").status_code == 200                                    # the cookie also opens OPDS
    assert client.get(BOOK).status_code == 200                                       # ... and downloads
    assert client.get("/login", headers=HTML).status_code == 303                     # already in: skip the form


def test_wrong_password_and_unknown_user_look_the_same(web):
    client, _ = web
    for user, pw in (("alice", "bad"), ("ghost", "bad")):
        r = login(client, user, pw)
        assert r.status_code == 401 and "Wrong user name or password." in r.text
        assert no_login_cookies(r)
    assert client.get("/", headers=HTML).status_code == 303


def test_login_is_refused_without_a_same_site_origin(web):
    client, _ = web
    assert post(client, "/login", {"username": "alice", "password": "pw-alice"}, origin=None).status_code == 403
    assert post(client, "/login", {"username": "alice", "password": "pw-alice"},
                origin="http://evil.example").status_code == 403
    ok = post(client, "/login", {"username": "alice", "password": "pw-alice"}, origin=None,
              referer="http://testserver/login")                                    # Referer is an accepted fallback
    assert ok.status_code == 303


def test_a_browser_that_sends_no_origin_or_referer_signs_in_with_the_form_token(web, caplog):
    """A Kobo e-reader's browser sends neither header with the login form: the token on the page and in a cookie vouches."""
    client, _ = web
    page = client.get("/login")
    token = page.text.split("name='form_token' value='")[1].split("'")[0]
    assert token and client.cookies.get("pluteus_login_form") == token
    creds = {"username": "alice", "password": "pw-alice"}
    assert post(client, "/login", dict(creds, form_token="wr\u00f8ng"), origin=None).status_code == 403                 # not ASCII: refused, not an error
    assert post(client, "/login", dict(creds, form_token="wrong"), origin=None).status_code == 403
    assert "refused POST /login as cross-site" in caplog.text and "token=wrong" in caplog.text
    assert post(client, "/login", dict(creds, form_token=token), origin="http://evil.example").status_code == 403
    assert post(client, "/login", dict(creds, form_token=token), origin="null").status_code == 303
    client.cookies.clear()
    client.get("/login")                                                       # a new page, a new token
    fresh = client.cookies.get("pluteus_login_form")
    assert post(client, "/login", dict(creds, form_token=fresh), origin=None).status_code == 303
    other = TestClient(client.app, follow_redirects=False)                     # another website cannot know the cookie
    assert post(other, "/login", dict(creds, form_token=fresh), origin=None).status_code == 403


KOBO_AGENT = ("Mozilla/5.0 (Linux; U; Android 2.0; en-us;) AppleWebKit/538.1 (KHTML, like Gecko) Version/4.0 Mobile Safari/538.1 "
              "(Kobo Touch 0377/4.38.21908)")


def test_a_kobo_opening_the_start_page_gets_the_e_reader_pages(web):
    """The Kobo's browser cannot run the normal pages (frames, scripts): its start page is the plain e-reader page."""
    client, _ = web
    login(client)
    r = client.get("/", headers=dict(HTML, **{"user-agent": KOBO_AGENT}))
    assert r.status_code == 303 and r.headers["location"] == "/ereader"
    assert client.get("/ereader", headers={"user-agent": KOBO_AGENT}).status_code == 200
    assert client.get("/", headers=HTML).status_code == 200                          # every other browser: unchanged
    signed_out = TestClient(client.app, follow_redirects=False)
    assert signed_out.get("/", headers=dict(HTML, **{"user-agent": KOBO_AGENT})).status_code == 303
    assert "/login" in signed_out.get("/", headers=dict(HTML, **{"user-agent": KOBO_AGENT})).headers["location"]


@pytest.mark.parametrize("target,expected", [
    ("/browse/comics", "/browse/comics"), ("/browse/comics?page=2", "/browse/comics?page=2"),
    ("//evil.example/x", "/"), ("https://evil.example/", "/"), ("\\\\evil.example", "/"),
    ("javascript:alert(1)", "/"), ("", "/"), ("/ok\r\nSet-Cookie: x=1", "/"), ("relative/path", "/")])
def test_post_login_redirect_is_only_ever_a_local_path(web, target, expected):
    client, _ = web
    assert login(client, next_url=target).headers["location"] == expected


def test_logout_ends_the_session_for_good(web):
    client, _ = web
    token = login(client).cookies.get("pluteus_session") or client.cookies.get("pluteus_session")
    assert post(client, "/logout", {}, origin=None).status_code == 403              # CSRF: nothing happened
    assert client.get("/", headers=HTML).status_code == 200
    r = post(client, "/logout", {})
    assert r.status_code == 303 and r.headers["location"] == "/login" and "Max-Age=0" in r.headers["set-cookie"]
    stolen = client.get("/", headers=dict(HTML, cookie="pluteus_session=%s" % token))
    assert stolen.status_code == 303                                                  # the old cookie is dead


def test_removing_a_user_or_changing_their_password_ends_their_sessions(web, cfg):
    client, app = web
    login(client)
    assert client.get("/", headers=HTML).status_code == 200
    changed = dict(cfg.users, alice=User("alice", hash_password("new-password", n=2 ** 4)))
    app.state.auth.set_users(changed)
    assert client.get("/", headers=HTML).status_code == 303                           # password changed -> signed out
    app.state.auth.set_users(cfg.users)
    login(client, "bob", "pw-bob")
    assert client.get("/", headers=HTML).status_code == 200
    app.state.auth.set_users({k: v for k, v in cfg.users.items() if k != "bob"})
    assert client.get("/", headers=HTML).status_code == 303                           # user removed -> signed out


# ---- throttling ------------------------------------------------------------------------------------------------------
def test_login_form_locks_after_five_failures_even_for_the_right_password(web):
    client, _ = web
    for _ in range(5):
        assert login(client, pw="wrong").status_code == 401
    r = login(client)                                                                  # correct, but locked
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0 and "Too many failed attempts" in r.text
    assert no_login_cookies(r)
    assert login(client, "bob", "pw-bob").status_code == 303                           # other accounts are not affected


def test_basic_logins_are_throttled_but_recent_good_ones_keep_working(web):
    client, _ = web
    assert client.get("/opds", headers=basic("alice", "pw-alice")).status_code == 200    # verified and remembered
    for i in range(5):                                                                  # five DIFFERENT guesses
        assert client.get("/opds", headers=basic("alice", "wrong%d" % i)).status_code == 401
    r = client.get("/opds", headers=basic("alice", "wrong-again"))
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert client.get("/opds", headers=basic("alice", "pw-alice")).status_code == 200   # a locked-out attacker can't lock the owner out
    assert client.get("/opds", headers=basic("bob", "pw-bob")).status_code == 200


def test_a_stale_password_resent_by_an_app_is_one_strike_not_a_lockout(web):
    client, _ = web
    for _ in range(40):                                                                # the same wrong header, over and over
        assert client.get("/opds", headers=basic("alice", "old-password")).status_code == 401
    assert client.get("/opds", headers=basic("alice", "pw-alice")).status_code == 200   # the owner is not locked out
    assert client.get("/opds", headers=basic("alice", "wrong-1")).status_code == 401    # a new wrong guess still counts


# ---- themes and settings ----------------------------------------------------------------------------------------------
def test_theme_choice_is_per_user_and_applied_to_every_page(web):
    client, app = web
    login(client)
    s = client.get("/settings", headers=HTML)
    assert s.status_code == 200 and all(("<option value='%s'" % t) in s.text for t in ("default", "night", "ocean", "sepia"))
    r = post(client, "/settings", {"theme": "ocean"})
    assert r.status_code == 303 and r.headers["location"] == "/settings?saved=1"
    home = client.get("/", headers=HTML).text
    assert "/theme/ocean/theme.css" in home and "/theme/default/theme.css" in home
    assert "Saved" in client.get("/settings?saved=1", headers=HTML).text
    post(client, "/settings", {"theme": "../nope"})                                    # invalid names are ignored
    assert "/theme/ocean/theme.css" in client.get("/", headers=HTML).text
    other = TestClient(app, follow_redirects=False)
    login(other, "bob", "pw-bob")
    assert "/theme/ocean/" not in other.get("/", headers=HTML).text                    # bob still has the default


def test_settings_needs_a_login_and_a_same_site_post(web):
    client, _ = web
    assert client.get("/settings", headers=HTML).status_code == 303
    login(client)
    assert post(client, "/settings", {"theme": "sepia"}, origin=None).status_code == 403
    assert post(client, "/settings", {"theme": "sepia"}, origin="http://evil.example").status_code == 403


def test_the_server_wide_theme_is_used_until_a_user_picks_one(cfg, tmp_path):
    client, _ = make(cfg, tmp_path, theme="sepia")
    assert "/theme/sepia/theme.css" in client.get("/login").text
    login(client)
    assert "/theme/sepia/theme.css" in client.get("/", headers=HTML).text


# ---- odds and ends ---------------------------------------------------------------------------------------------------------
def test_the_anonymous_user_does_not_hide_the_login_form(cfg, tmp_path):
    client, _ = make(cfg, tmp_path, anonymous_user="carol")
    assert client.get("/login").status_code == 200
    page = client.get("/", headers=HTML)
    assert page.status_code == 200 and "Sign out" in page.text and "(carol)" in page.text                  # browsing as the guest
    assert login(client).status_code == 303


@pytest.mark.parametrize("changes,headers,secure", [
    ({}, {}, False), ({"cookie_secure": "always"}, {}, True), ({"cookie_secure": "never"}, {"x-forwarded-proto": "https"}, False),
    ({"trust_proxy": True}, {"x-forwarded-proto": "https"}, True), ({"trust_proxy": False}, {"x-forwarded-proto": "https"}, False)])
def test_cookie_secure_flag_follows_the_config(cfg, tmp_path, changes, headers, secure):
    client, _ = make(cfg, tmp_path, **changes)
    r = post(client, "/login", {"username": "alice", "password": "pw-alice"}, **headers)
    assert ("Secure" in r.headers["set-cookie"]) is secure


def test_reading_progress_shows_up_as_a_badge(web):
    client, app = web
    login(client)
    app.state.state.put_progress("alice", "books", "Good Author/Real Book.epub", "loc", 0.42)
    html = client.get("/browse/books/Good%20Author", headers=HTML).text
    assert "42%" in html


# ---- locks, known devices and reader apps -----------------------------------------------------------------------------
def guess(client, user="alice", pw="wrong"):
    return login(client, user, pw)


def test_an_attacker_locks_the_name_but_the_owners_known_browser_still_gets_in(cfg, tmp_path):
    owner, app = make(cfg, tmp_path)
    assert login(owner).status_code == 303 and "pluteus_device" in owner.cookies          # the owner has logged in before
    attacker = TestClient(app, follow_redirects=False)                                    # a different device: no cookie
    for i in range(5):
        assert guess(attacker, pw="guess%d" % i).status_code == 401
    assert guess(attacker, pw="guess-again").status_code == 429                           # the name is locked for strangers
    assert login(attacker).status_code == 429                                             # even the RIGHT password, from a stranger
    owner.cookies.delete("pluteus_session")                                               # signed out: log in again from the known browser
    r = login(owner)
    assert r.status_code == 303 and "pluteus_session" in r.headers["set-cookie"]


def test_a_known_browsers_typos_do_not_lock_the_account_for_everyone_else(cfg, tmp_path):
    owner, app = make(cfg, tmp_path)
    login(owner)
    for i in range(4):
        assert guess(owner, pw="typo%d" % i).status_code == 401
    stranger = TestClient(app, follow_redirects=False)
    assert login(stranger).status_code == 303                                             # the account is not locked
    assert guess(owner, pw="typo5").status_code == 401                                    # the 5th typo is the owner's own limit
    assert login(owner).status_code == 429                                                # that device waits ...
    assert login(TestClient(app, follow_redirects=False)).status_code == 303              # ... everyone else does not


def test_the_device_cookie_is_per_user_hardened_and_never_stored_in_clear(cfg, tmp_path):
    client, app = make(cfg, tmp_path, trust_proxy=True)
    r = client.post("/login", content=urlencode({"username": "alice", "password": "pw-alice"}),
                    headers={**FORM, "origin": "http://testserver", "x-forwarded-proto": "https"})
    device = [h for h in r.headers.get_list("set-cookie") if h.startswith("pluteus_device=")][0]
    assert "HttpOnly" in device and "Secure" in device and "SameSite=lax" in device.replace("Lax", "lax") and "Max-Age=31536000" in device
    token = device.split("=", 1)[1].split(";", 1)[0]
    assert app.state.state.get_device(token) is None                                      # only its hash is stored
    from pluteus.sessions import hash_token
    assert app.state.state.get_device(hash_token(token))["username"] == "alice"
    bob_attacker = TestClient(app, follow_redirects=False, cookies={"pluteus_device": token})
    for i in range(5):
        guess(bob_attacker, user="bob", pw="x%d" % i)
    assert login(bob_attacker, "bob", "pw-bob").status_code == 429                        # alice's device is nobody's for bob


def test_a_changed_password_makes_every_old_device_a_stranger_again(cfg, tmp_path):
    owner, app = make(cfg, tmp_path)
    login(owner)
    users = dict(app.state.auth.users)
    users["alice"] = dataclasses.replace(users["alice"], password_hash=hash_password("new-password-1", n=2 ** 4))
    app.state.auth.set_users(users)
    attacker = TestClient(app, follow_redirects=False)
    for i in range(5):
        guess(attacker, pw="g%d" % i)
    assert login(owner, pw="new-password-1").status_code == 429                           # the old device is no longer trusted


def test_known_devices_survive_a_restart(cfg, tmp_path):
    owner, app = make(cfg, tmp_path)
    login(owner)
    cookies = dict(owner.cookies)
    again, app2 = make(cfg, tmp_path)                                                    # same data dir: a restarted server
    again.cookies.update({"pluteus_device": cookies["pluteus_device"]})
    attacker = TestClient(app2, follow_redirects=False)
    for i in range(5):
        guess(attacker, pw="g%d" % i)
    assert login(again).status_code == 303


def test_a_reader_app_that_logged_in_before_keeps_working_while_guessers_are_locked_out(web):
    client, app = web
    assert client.get("/opds", headers=basic("alice", "pw-alice")).status_code == 200    # the app's credentials verify once
    for i in range(5):
        assert client.get("/opds", headers=basic("alice", "guess%d" % i)).status_code == 401
    assert client.get("/opds", headers=basic("alice", "guess-more")).status_code == 429   # the name is locked
    app.state.auth._cache.clear()                                                        # the 5 minute cache has run out
    assert client.get("/opds", headers=basic("alice", "pw-alice")).status_code == 200    # the verified header still passes
    app.state.auth._trusted.clear()
    assert client.get("/opds", headers=basic("alice", "pw-alice")).status_code == 429    # a never-verified one does not


def test_a_new_lock_is_logged_without_the_guesses(web, caplog):
    import logging
    client, _ = web
    with caplog.at_level(logging.WARNING, logger="pluteus"):
        for i in range(5):
            guess(client, pw="secret-guess-%d" % i)
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "login for 'alice' is locked for" in text and "lock number 1" in text and "secret-guess" not in text


def test_a_do_nothing_service_worker_makes_the_site_installable(cfg, tmp_path):
    client, _ = make(cfg, tmp_path)
    r = client.get("/sw.js")                                                        # public, like the manifest: no login needed
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert "no-cache" in r.headers["cache-control"] or "no-store" in r.headers["cache-control"]
    assert "addEventListener('fetch'" in r.text and "respondWith" in r.text.split("//")[-1] and "caches." not in r.text   # caches nothing
    script = client.get("/static/scheme.js").text
    assert "serviceWorker.register" in script and "sw.js" in script


def test_the_scheme_choice_is_kept_in_a_cookie_so_the_site_and_the_admin_page_share_it():
    import os
    js = open(os.path.join(os.path.dirname(__file__), "..", "pluteus", "static", "scheme.js"), encoding="utf-8").read()
    assert "document.cookie" in js and "max-age=31536000" in js and "SameSite=Lax" in js      # cookies are shared between ports of one address
    assert "function remember(value)" in js and js.count("remember(") >= 3                     # used on load (carry over) and on every toggle
    assert 'location.protocol === "https:"' in js                                               # Secure only where https is in use


def test_the_bar_buttons_sit_together_on_the_right_with_one_size_and_frame(web):
    """Settings, dark/light, Admin and Sign out: one group after the spacer, all framed buttons of at least 40 px (a thumb on a phone)."""
    client, _ = web
    login(client)
    home = client.get("/", headers=dict(HTML, **{"sec-fetch-dest": "iframe"})).text
    bar = home[home.index("<header class='pl-bar'>"):home.index("</header>")]
    spacer = bar.index("pl-spacer")
    settings = bar.index("title='Settings'")
    assert spacer < settings < bar.index("pl-scheme") < bar.index("title='Sign out")
    tag = bar[bar.rindex("<a ", 0, settings):settings]
    assert "pl-btn" in tag and "pl-bar-link" in tag
    css = client.get("/static/base.css").text
    assert ".pl-bar .pl-btn, .pl-bar a.pl-bar-link { min-width: 40px; min-height: 40px;" in css
