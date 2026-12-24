"""The app key as the password of reader apps (OPDS), WebDAV and downloads: read only, never an admin or an uploader."""
import pytest
from conftest import basic
from starlette.testclient import TestClient

from pluteus.adminapp import create_admin_app
from pluteus.app import create_app
from pluteus.auth import hash_password
from pluteus.config import load_config

KEY = "alice-reader-key-123"


@pytest.fixture
def setup(tmp_path):
    books = tmp_path / "books"
    books.mkdir()
    (books / "a.epub").write_bytes(b"EPUB" * 20)
    text = ('[server]\nport = 8080\nadmin_port = 8101\nwebdav = true\ndata_dir = "%s"\nuploads_dir = "%s"\n\n[[roots]]\nname = "books"\npath = "%s"\n\n'
            '[[users]]\nname = "alice"\npassword_hash = "%s"\nroots = ["*"]\nadmin = true\n\n[[server_users]]\nname = "phone"\n'
            % (str(tmp_path / "data").replace("\\", "/"), str(tmp_path / "up").replace("\\", "/"), str(books).replace("\\", "/"),
               hash_password("pw-alice", n=2 ** 4)))
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8", newline="")
    app = create_app(load_config(str(path)), config_path=str(path), reload_interval=0.0)
    app.state.state.set_appkey("alice", KEY)
    return TestClient(app), app, TestClient(create_admin_app(app), follow_redirects=False)


def test_the_key_works_as_a_basic_password_for_reading(setup):
    c, _, _ = setup
    key = basic("alice", KEY)
    assert c.get("/opds/books", headers=key).status_code == 200
    assert c.get("/dl/books/a.epub", headers=key).content.startswith(b"EPUB")
    assert c.request("PROPFIND", "/dav/books/", headers=key).status_code == 207
    assert c.get("/opds/books", headers=basic("alice", "pw-alice")).status_code == 200            # the real password still works
    assert c.get("/opds/books", headers=basic("alice", "wrong")).status_code == 401


def test_a_key_login_cannot_write_or_become_a_session(setup):
    c, _, _ = setup
    key = basic("alice", KEY)
    r = c.post("/upload/uploads", headers={**key, "Origin": "http://testserver"}, content=b"x")
    assert r.status_code in (403, 404)
    assert c.post("/settings", headers={**key, "Origin": "http://testserver"}, content="theme=gold").status_code == 403
    login = c.post("/login", data={"username": "alice", "password": KEY}, headers={"Origin": "http://testserver"}, follow_redirects=False)
    assert login.status_code != 303 or "pluteus_session" not in login.headers.get("set-cookie", "")      # the form wants the password
    assert c.get("/", headers={"Accept": "text/html"}, follow_redirects=False).status_code in (303, 401)  # no cookie was given


def test_a_key_cannot_write_progress_or_bookmarks_either(setup):
    c, _, _ = setup
    key = {**basic("alice", KEY), "Origin": "http://testserver"}
    assert c.put("/api/progress/books/a.epub", json={"locator": "x", "percent": 0.5}, headers=key).status_code == 403
    assert c.get("/api/progress/books/a.epub", headers=key).status_code == 200                      # reading is fine
    real = {**basic("alice", "pw-alice"), "Origin": "http://testserver"}
    assert c.put("/api/progress/books/a.epub", json={"locator": "x", "percent": 0.5}, headers=real).status_code == 200


def test_a_removed_user_does_not_leave_a_key_behind(setup, tmp_path):
    c, app, admin = setup
    app.state.state.set_appkey("ghost", "ghost-key")
    assert app.state.state.purge_appkeys({"alice"}) == 1
    assert app.state.state.get_appkey("ghost") is None and app.state.state.get_appkey("alice") == KEY


def test_the_access_log_hides_secrets():
    from pluteus.app import _logged_target
    scope = {"path": "/rest/ping.view", "query_string": b"u=alice&p=SECRET&apiKey=K&t=T&s=S&f=json&id=7"}
    shown = _logged_target(scope)
    assert "SECRET" not in shown and "apiKey=***" in shown and "u=alice" in shown and "id=7" in shown
    assert _logged_target({"path": "/pluteus/join/abc123", "query_string": b""}) == "/pluteus/join/***"


def test_a_key_login_is_never_an_admin(setup):
    _, _, admin = setup
    assert admin.get("/", headers=basic("alice", KEY)).status_code in (401, 403)
    assert admin.get("/", headers=basic("alice", "pw-alice")).status_code == 200


# ---- server users: another pluteus server's key (linked libraries) ----------------------------------------------------
POST_AS_ALICE = {**basic("alice", "pw-alice"), "origin": "http://testserver", "content-type": "application/x-www-form-urlencoded"}


def test_a_server_user_cannot_sign_in_anywhere_with_its_key(setup):
    site, app, admin = setup
    state = app.state.state
    key = state.make_link_key("phone")
    assert state.link_key_user(key) == "phone"
    for password in (key, ""):                                                                       # the key, and no password at all
        who = basic("phone", password)
        assert site.get("/opds/books", headers=who).status_code == 401
        assert site.request("PROPFIND", "/dav/books/", headers=who).status_code == 401
        assert site.get("/api/progress/books/a.epub", headers=who).status_code == 401
        assert admin.get("/", headers=who).status_code == 401
        assert admin.get("/users", headers=who).status_code == 401
    assert site.get("/k/%s/opds/books" % key).status_code in (401, 404)                              # the address form of an app key
    login = site.post("/login", data={"username": "phone", "password": key}, headers={"Origin": "http://testserver"}, follow_redirects=False)
    assert "pluteus_session" not in login.headers.get("set-cookie", "")
    assert site.get("/opds/books", headers=basic("alice", key)).status_code == 401                  # nor as another user


def test_a_server_key_that_is_revoked_or_replaced_stops_at_once(setup):
    _, app, admin = setup
    state = app.state.state
    key = state.make_link_key("phone")
    newer = state.make_link_key("phone")
    assert state.link_key_user(key) is None and state.link_key_user(newer) == "phone"              # one key per server user
    assert admin.post("/users/server/revoke", content="name=phone", headers=POST_AS_ALICE).status_code == 303
    assert state.link_key_user(newer) is None
    assert admin.post("/users/server/revoke", content="name=phone", headers=basic("alice", "pw-alice")).status_code == 403   # same-site posts only


def test_a_server_user_taken_out_of_the_file_loses_its_key(setup, tmp_path):
    site, app, _ = setup
    key = app.state.state.make_link_key("phone")
    path = tmp_path / "config.toml"
    path.write_text(path.read_text(encoding="utf-8").replace('[[server_users]]\nname = "phone"\n', ""), encoding="utf-8", newline="")
    site.get("/opds/books", headers=basic("alice", "pw-alice"))                                      # any request notices the changed file
    assert app.state.state.link_key_user(key) is None
    left_over = app.state.state.make_link_key("gone")                                                 # in the database but not in the file: removed while stopped
    create_app(load_config(str(path)), config_path=str(path), reload_interval=0.0)                    # a start
    assert app.state.state.link_key_user(left_over) is None


def test_the_clear_key_is_never_on_disk_or_in_the_log_and_the_page_shows_a_fingerprint_and_last_seen(setup, tmp_path, caplog):
    caplog.set_level("DEBUG")
    _, app, admin = setup
    state = app.state.state
    key = state.make_link_key("phone")
    page = admin.get("/users", headers=basic("alice", "pw-alice")).text
    assert "phone" in page and key[:8] in page and "never" in page                                   # a row: its key's first characters, not used yet
    assert state.link_key_user(key) == "phone"
    assert "just now" in admin.get("/users", headers=basic("alice", "pw-alice")).text                # last seen
    admin.post("/users/server/revoke", content="name=phone", headers=POST_AS_ALICE)
    gone = state.make_link_key("phone")
    on_disk = b"".join(p.read_bytes() for p in (tmp_path / "data").iterdir() if p.is_file())          # the database, its write-ahead log and the rest
    shown = admin.get("/users", headers=basic("alice", "pw-alice")).text
    for secret in (key, gone):
        assert secret.encode() not in on_disk and secret not in caplog.text and secret not in shown


def test_making_or_revoking_a_key_stops_old_logins_at_once(setup):
    c, app, admin = setup
    key = basic("alice", KEY)
    assert c.get("/opds/books", headers=key).status_code == 200                                    # now cached
    r = admin.post("/users/appkey/revoke", content="name=alice", headers={**basic("alice", "pw-alice"), "origin": "http://testserver",
                                                                         "content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 303
    assert c.get("/opds/books", headers=key).status_code == 401
