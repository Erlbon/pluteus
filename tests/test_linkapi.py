"""The /link/v1 API: another pluteus server's key opens it and nothing else, and what it gets is only what that server user was given."""
import http.server
import re
import threading
import time
from urllib.parse import urlencode

import pytest
from cbz_factory import make_cbz, png
from conftest import basic
from epub_factory import make_epub
from starlette.testclient import TestClient

from pluteus import linkclient
from pluteus.adminapp import create_admin_app
from pluteus.app import create_app
from pluteus.auth import hash_password
from pluteus.config import ConfigError, load_config, parse_config
from pluteus.state import StateDB

ORIGIN = {"Origin": "http://testserver"}
SERVERS = ('[[server_users]]\nname = "home"\nroots = ["books"]\n\n'                                   # the defaults: no adult, no video
           '[[server_users]]\nname = "lover"\nroots = ["books", "comics"]\nadult = true\nvideo = true\n')


def bearer(key):
    return {"Authorization": "Bearer " + key}


@pytest.fixture
def setup(tmp_path):
    books, comics = tmp_path / "books", tmp_path / "comics"
    make_epub(str(books / "a.epub"), title="The Real Title", authors=("Good Author",), calibre_series="Great Saga", series_index="3")
    (books / "Kids").mkdir()
    (books / "Adult Shelf").mkdir()
    (books / "Adult Shelf" / ".adult").write_bytes(b"")
    (books / "Adult Shelf" / "secret.epub").write_bytes(b"ADULT" * 10)
    (books / "Hidden Club").mkdir()
    (books / "Hidden Club" / ".private").write_bytes(b"")                                              # administrators only
    (books / "Hidden Club" / "p.epub").write_bytes(b"PRIVATE" * 10)
    (books / "film.mp4").write_bytes(b"FILM" * 10)
    (books / "plain.txt").write_bytes(b"words")
    make_cbz(comics / "c.cbz", [("1.png", png((250, 0, 0))), ("2.png", png((0, 250, 0)))])
    (tmp_path / "secret.txt").write_bytes(b"outside the library")
    text = ('[server]\nport = 8080\n\n[[roots]]\nname = "books"\npath = "%s"\n\n[[roots]]\nname = "comics"\npath = "%s"\n\n'
            '[[users]]\nname = "alice"\npassword_hash = "%s"\nroots = ["*"]\nadult = true\nadmin = true\n\n%s'
            % (str(books).replace("\\", "/"), str(comics).replace("\\", "/"), hash_password("pw-alice", n=2 ** 4), SERVERS))
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8", newline="")
    app = create_app(load_config(str(path)), config_path=str(path), reload_interval=0.0)
    state = app.state.state
    return TestClient(app), app, {"home": bearer(state.make_link_key("home")), "lover": bearer(state.make_link_key("lover"))}, path


def names(response):
    return [e["name"] for e in response.json()["entries"]]


def test_a_link_key_opens_the_api_which_says_what_it_supports_and_lists_a_folder(setup):
    site, app, keys, _ = setup
    about = site.get("/link/v1", headers=keys["home"])
    assert about.status_code == 200
    facts = about.json()
    assert facts["api"] == 1 and facts["pluteus"] and "browse" in facts["supports"] and "download" in facts["supports"]
    assert [lib["name"] for lib in facts["libraries"]] == ["books"] and facts["adult"] is False and facts["video"] is False
    assert app.state.state.link_keys()["home"][2] is not None                                         # "last seen" is noted now
    answer = site.get("/link/v1/browse/books", headers=keys["home"])
    by_name = {e["name"]: e for e in answer.json()["entries"]}
    assert by_name["a.epub"]["meta"]["title"] == "The Real Title" and by_name["a.epub"]["meta"]["series"] == "Great Saga"
    assert by_name["Kids"]["dir"] is True and by_name["plain.txt"]["kind"] == "text"
    assert "pytest-of" not in answer.text                                                              # no real location on this server is ever sent
    assert site.get("/link/v1/dl/books/plain.txt", headers=keys["home"]).content == b"words"


@pytest.mark.parametrize("address", ["/link/v1", "/link/v1/browse/books", "/link/v1/dl/books/plain.txt"])
def test_only_a_link_key_opens_it(setup, address):
    site, app, keys, _ = setup
    state = app.state.state
    state.set_appkey("alice", "alice-app-key-123")
    login = TestClient(app)
    assert login.post("/login", data={"username": "alice", "password": "pw-alice"}, headers=ORIGIN, follow_redirects=False).status_code == 303
    revoked = bearer(state.make_link_key("lover"))
    state.revoke_link_key("lover")
    for who in ({}, bearer("plk_not-a-key"), revoked, bearer("alice-app-key-123"), bearer("pw-alice"),
                basic("alice", "pw-alice"), basic("alice", "alice-app-key-123"), basic("home", "x")):
        assert site.get(address, headers=who).status_code == 401, who
    assert login.get(address).status_code == 401                                                       # a signed-in browser is no server either
    assert site.get(address, headers=keys["home"]).status_code == 200


def test_a_link_key_opens_nothing_else(setup):
    site, _, keys, _ = setup
    for address in ("/browse/books", "/dl/books/plain.txt", "/opds/books", "/api/progress/books/a.epub"):      # four: a fifth wrong login would lock the throttle
        assert site.get(address, headers=keys["lover"], follow_redirects=False).status_code in (303, 401, 404), address


def test_it_gives_a_server_user_only_its_own_libraries_never_the_secrets_and_never_a_write(setup):
    site, _, keys, _ = setup
    home = keys["home"]
    assert site.get("/link/v1/browse/comics", headers=home).status_code == 404                        # a library it was not given
    assert site.get("/link/v1/cbz/comics/c.cbz?page=0", headers=home).status_code == 404
    assert site.get("/link/v1/browse/uploads", headers=home).status_code == 404                        # a server user has no upload folder
    assert site.get("/link/v1/browse/books/Hidden%20Club", headers=keys["lover"]).status_code == 404   # .private holds even with the adult right
    assert "Hidden Club" not in names(site.get("/link/v1/browse/books", headers=keys["lover"]))
    assert site.get("/link/v1/dl/books/Hidden%20Club/p.epub", headers=keys["lover"]).status_code == 404
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        for address in ("/link/v1", "/link/v1/browse/books", "/link/v1/dl/books/plain.txt", "/link/v1/dl/books/new.txt"):
            assert site.request(method, address, headers={**keys["lover"], **ORIGIN}, content=b"x").status_code == 405, (method, address)
    assert site.get("/link/v1/dl/books/new.txt", headers=keys["lover"]).status_code == 404


def test_adult_folders_are_left_out_unless_the_server_user_has_the_right_and_then_they_are_marked(setup):
    site, _, keys, _ = setup
    assert "Adult Shelf" not in names(site.get("/link/v1/browse/books", headers=keys["home"]))
    assert site.get("/link/v1/browse/books/Adult%20Shelf", headers=keys["home"]).status_code == 404   # also by its address
    assert site.get("/link/v1/dl/books/Adult%20Shelf/secret.epub", headers=keys["home"]).status_code == 404
    top = {e["name"]: e for e in site.get("/link/v1/browse/books", headers=keys["lover"]).json()["entries"]}
    assert top["Adult Shelf"]["adult"] is True and top["Kids"]["adult"] is False and top["a.epub"]["adult"] is False
    inside = site.get("/link/v1/browse/books/Adult%20Shelf", headers=keys["lover"]).json()
    assert inside["adult"] is True and all(e["adult"] for e in inside["entries"])                     # what is inside one is marked as well
    assert site.get("/link/v1/dl/books/Adult%20Shelf/secret.epub", headers=keys["lover"]).content == b"ADULT" * 10


def test_video_is_left_out_unless_switched_on_for_that_server_user(setup):
    site, _, keys, _ = setup
    assert "film.mp4" not in names(site.get("/link/v1/browse/books", headers=keys["home"]))
    assert "plain.txt" in names(site.get("/link/v1/browse/books", headers=keys["home"]))
    assert site.get("/link/v1/dl/books/film.mp4", headers=keys["home"]).status_code == 404            # also by its address
    assert "film.mp4" in names(site.get("/link/v1/browse/books", headers=keys["lover"]))
    assert site.get("/link/v1/dl/books/film.mp4", headers=keys["lover"]).content == b"FILM" * 10
    assert site.get("/link/v1", headers=keys["lover"]).json()["video"] is True


def test_comic_pages_come_through_with_the_page_count(setup):
    site, _, keys, _ = setup
    listing = site.get("/link/v1/browse/comics", headers=keys["lover"]).json()["entries"]
    assert listing[0]["name"] == "c.cbz" and listing[0]["pages"] == 2
    assert site.get("/link/v1/cbz/comics/c.cbz?page=1", headers=keys["lover"]).content == png((0, 250, 0))
    assert site.get("/link/v1/cbz/comics/c.cbz?page=2", headers=keys["lover"]).status_code == 404


def test_a_right_taken_away_in_the_file_stops_at_once_and_a_removed_server_user_loses_the_key(setup):
    site, _, keys, path = setup
    assert "film.mp4" in names(site.get("/link/v1/browse/books", headers=keys["lover"]))
    path.write_text(path.read_text(encoding="utf-8").replace("adult = true\nvideo = true\n", ""), encoding="utf-8", newline="")
    listing = site.get("/link/v1/browse/books", headers=keys["lover"])
    assert "film.mp4" not in names(listing) and "Adult Shelf" not in names(listing)
    path.write_text(path.read_text(encoding="utf-8").replace('[[server_users]]\nname = "lover"\nroots = ["books", "comics"]\n', ""),
                    encoding="utf-8", newline="")
    assert site.get("/link/v1", headers=keys["lover"]).status_code == 401


def test_a_server_user_cannot_be_given_upload_admin_or_notes_or_a_library_that_does_not_exist(tmp_path):
    (tmp_path / "books").mkdir()
    base = {"roots": [{"name": "books", "path": str(tmp_path / "books")}], "users": [{"name": "u", "password_hash": "scrypt$1$2$3$4$5"}]}
    for key in ("upload", "admin", "notes", "password_hash"):
        with pytest.raises(ConfigError, match="unknown key"):
            parse_config({**base, "server_users": [{"name": "phone", key: True}]})
    with pytest.raises(ConfigError, match="unknown root"):
        parse_config({**base, "server_users": [{"name": "phone", "roots": ["nope"]}]})
    plain = parse_config({**base, "server_users": [{"name": "phone"}]}).server_users["phone"]
    assert plain.roots == () and plain.adult is False and plain.video is False                          # nothing shared until the owner says so


# ---- the invite: a one-time code that another server swaps for the key (card 100A) ---------------------------------------------------
def accept(site, code):
    return site.post("/link/v1/accept", json={"code": code})


def test_an_invite_gives_the_key_once_and_not_after_its_life_and_a_new_invite_replaces_the_old_one(setup):
    site, app, _, _ = setup
    state = app.state.state
    first = state.make_link_invite("home")
    got = accept(site, first)
    assert got.status_code == 200 and got.json()["key"].startswith("plk_") and got.headers["cache-control"] == "no-store"
    assert site.get("/link/v1", headers=bearer(got.json()["key"])).status_code == 200                      # the key is a working one
    assert accept(site, first).status_code == 403                                                          # one use
    old, new = state.make_link_invite("home"), state.make_link_invite("home")
    assert accept(site, old).status_code == 403 and accept(site, new).status_code == 200                   # the second invite replaced the first
    assert site.get("/link/v1", headers=bearer(got.json()["key"])).status_code == 401                      # and its key replaced the first key
    late = state.make_link_invite("home")
    assert state.take_link_invite(late, now=time.time() + StateDB.LINK_INVITE_SECONDS + 1) is None         # a short life


def test_a_wrong_code_is_refused_and_counted_and_five_turn_the_address_away(setup):
    site, app, _, _ = setup
    right = app.state.state.make_link_invite("home")
    for wrong in ("pli_nothing", "", None, 12):
        assert accept(site, wrong).status_code == 403
    assert site.post("/link/v1/accept", content=b"not json").status_code == 403                              # the fifth
    turned_away = accept(site, right)
    assert turned_away.status_code == 429 and "retry-after" in turned_away.headers                         # even the right one now: guesses are over
    assert site.get("/link/v1/accept").status_code == 405


def test_an_invite_for_a_server_user_taken_out_of_the_file_gives_nothing(setup):
    site, app, _, path = setup
    code = app.state.state.make_link_invite("home")
    path.write_text(path.read_text(encoding="utf-8").replace('[[server_users]]\nname = "home"\nroots = ["books"]\n', ""), encoding="utf-8", newline="")
    site.get("/link/v1")                                                                                    # any request notices the changed file
    assert accept(site, code).status_code == 403 and app.state.state.link_keys().get("home") is None


ADMIN = {**basic("alice", "pw-alice"), "origin": "http://testserver", "content-type": "application/x-www-form-urlencoded"}


def server(tmp_path, name, extra="", reload_interval=0.0):
    """A whole pluteus server in its own folder with its own data folder: (app, the site, its admin page)."""
    folder = tmp_path / name
    (folder / "books").mkdir(parents=True)
    (folder / "books" / "a.txt").write_bytes(b"words")
    path = folder / "config.toml"
    path.write_text('[server]\nport = 8080\nadmin_port = 8101\ndata_dir = "%s"\n\n[[roots]]\nname = "books"\npath = "%s"\n\n'
                    '[[users]]\nname = "alice"\npassword_hash = "%s"\nroots = ["*"]\nadmin = true\n\n%s'
                    % (str(folder / "data").replace("\\", "/"), str(folder / "books").replace("\\", "/"), hash_password("pw-alice", n=2 ** 4), extra),
                    encoding="utf-8", newline="")
    app = create_app(load_config(str(path)), config_path=str(path), reload_interval=reload_interval)
    return app, TestClient(app), TestClient(create_admin_app(app), follow_redirects=False)


def link_to(monkeypatch, sharing_site):
    """The receiving server's outgoing calls go to the sharing server's own test client: two servers in one process (card 88)."""
    def send(address, method, path, key="", body=None):
        answer = sharing_site.request(method, path, headers=bearer(key) if key else {}, json=body)
        return answer.status_code, answer.content
    monkeypatch.setattr(linkclient, "send", send)


def test_two_servers_swap_the_key_through_an_invite_and_nobody_sees_or_keeps_it_in_clear(tmp_path, monkeypatch, caplog):
    caplog.set_level("DEBUG")
    sharing, sharing_site, sharing_admin = server(tmp_path, "sharing", '[[server_users]]\nname = "home"\nroots = ["books"]\n')
    receiving, _, receiving_admin = server(tmp_path, "receiving")
    link_to(monkeypatch, sharing_site)
    made = sharing_admin.post("/users/server/invite", content="name=home", headers=ADMIN)
    invite = re.search(r"pluteus-link:[^<> ]+", made.text).group(0)
    code = invite.rsplit("/", 1)[1]
    assert invite.startswith("pluteus-link:http://testserver:8080/pli_") and "no key yet" in made.text
    assert code not in sharing_admin.get("/users", headers=basic("alice", "pw-alice")).text                  # shown once
    pasted = receiving_admin.post("/users/linked", content=urlencode({"invite": invite, "name": "Home"}), headers=ADMIN)
    assert pasted.status_code == 303 and "linked" in pasted.headers["location"]
    page = receiving_admin.get("/users", headers=basic("alice", "pw-alice")).text
    assert "Home" in page and "http://testserver:8080" in page
    assert list(sharing.state.state.link_keys()) == ["home"]                                                 # the key exists on the sharing side, hashed
    address, blob, _ = receiving.state.state.linked_get("Home")
    opened = receiving.state.link_vault().open(blob, "linked", "Home")["key"]
    assert sharing.state.state.link_key_user(opened) == "home"                                               # the sealed key is the one that was swapped
    status, answer = linkclient.send(address, "GET", "/link/v1", key=opened)                                 # and the receiving side can now call /link/v1
    assert status == 200 and b'"books"' in answer
    on_disk = b"".join(p.read_bytes() for folder in ("sharing", "receiving") for p in (tmp_path / folder / "data").iterdir() if p.is_file())
    for secret in (opened, code):
        assert secret.encode() not in on_disk and secret not in caplog.text and secret not in page
    assert accept(sharing_site, code).status_code == 403                                                     # the invite was used up
    sharing_admin.post("/users/server/revoke", content="name=home", headers=ADMIN)
    assert linkclient.send(address, "GET", "/link/v1", key=opened)[0] == 401                                 # a revoked key ends the link
    receiving_admin.post("/users/linked/remove", content="name=Home", headers=ADMIN)
    assert receiving.state.state.linked_list() == {}


def test_a_bad_invite_says_why_and_stores_nothing(tmp_path, monkeypatch):
    sharing, sharing_site, _ = server(tmp_path, "sharing", '[[server_users]]\nname = "home"\nroots = ["books"]\n')
    receiving, _, receiving_admin = server(tmp_path, "receiving")
    link_to(monkeypatch, sharing_site)
    invite = "pluteus-link:http://testserver:8080/" + sharing.state.state.make_link_invite("home")
    refused = {}
    for what, text in (("not an invite", "http://testserver:8080/pli_abcdefghij"), ("incomplete", "pluteus-link:testserver/xx"),
                       ("wrong", "pluteus-link:http://testserver:8080/pli_abcdefghijklmnop")):
        refused[what] = receiving_admin.post("/users/linked", content=urlencode({"invite": text}), headers=ADMIN)
        assert refused[what].status_code == 400
    assert "not an invite" in refused["not an invite"].text.lower() and "not valid" in refused["wrong"].text
    assert receiving_admin.post("/users/linked", content=urlencode({"invite": invite}), headers=ADMIN).status_code == 303
    again = receiving_admin.post("/users/linked", content=urlencode({"invite": invite}), headers=ADMIN)       # used: says so, keeps the first link
    assert again.status_code == 400 and "already used" in again.text and list(receiving.state.state.linked_list()) == ["testserver"]
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: (404, b"Not found"))                              # a server of another version, or not pluteus
    other = receiving_admin.post("/users/linked", content=urlencode({"invite": invite, "name": "other"}), headers=ADMIN)
    assert other.status_code == 400 and "older or newer" in other.text and "other" not in receiving.state.state.linked_list()


def invite_for(admin, name):
    made = admin.post("/users/server/invite", content=urlencode({"name": name}), headers=ADMIN)
    return re.search(r"pluteus-link:[^<> ]+", made.text).group(0).rsplit("/", 1)[1]


def test_a_server_user_added_on_the_page_is_written_to_the_file_and_works_at_once_even_before_the_file_is_noticed(tmp_path):
    sharing, site, admin = server(tmp_path, "sharing", "# my own note\n", reload_interval=3600)
    path = tmp_path / "sharing" / "config.toml"
    site.get("/link/v1")                                                                                      # the one look at the file; the next is an hour away
    added = admin.post("/users/server/add", content=urlencode([("name", "phone"), ("root", "books"), ("video", "on")]), headers=ADMIN)
    assert added.status_code == 303 and "serveradded" in added.headers["location"]
    text = path.read_text(encoding="utf-8")
    assert "# my own note" in text and '[[server_users]]\nname = "phone"\nroots = ["books"]\nvideo = true' in text
    page = admin.get("/users", headers=basic("alice", "pw-alice")).text
    assert "phone" in page and "&middot; video" in page and "&middot; adult" not in page                      # the row shows what it was given
    got = accept(site, invite_for(admin, "phone"))
    assert got.status_code == 200
    assert "a.txt" in names(site.get("/link/v1/browse/books", headers=bearer(got.json()["key"])))


def test_removing_a_server_user_takes_its_entry_key_and_pending_invite_away_for_good(tmp_path):
    keep = '# kept\n[[server_users]]\nname = "home"\nroots = ["books"]\n\n[[server_users]]\nname = "phone"\nroots = ["books"]\n'
    sharing, site, admin = server(tmp_path, "sharing", keep)
    path = tmp_path / "sharing" / "config.toml"
    key = accept(site, invite_for(admin, "home")).json()["key"]
    waiting = invite_for(admin, "home")                                                                       # made, not yet used
    removed = admin.post("/users/server/remove", content="name=home", headers=ADMIN)
    assert removed.status_code == 303 and "serverremoved" in removed.headers["location"]
    text = path.read_text(encoding="utf-8")
    assert 'name = "home"' not in text and 'name = "phone"' in text and "# kept" in text
    assert site.get("/link/v1", headers=bearer(key)).status_code == 401
    admin.post("/users/server/add", content=urlencode([("name", "home"), ("root", "books")]), headers=ADMIN)    # the same name again
    assert accept(site, waiting).status_code == 403 and site.get("/link/v1", headers=bearer(key)).status_code == 401   # nothing came back with it


@pytest.mark.parametrize("name, said", [("alice", "same name"), ("home", "already exists"), ("two words", "letters, digits"), ("", "needs a name")])
def test_a_server_user_that_clashes_with_a_user_or_another_or_has_an_odd_name_is_refused_and_nothing_is_written(tmp_path, name, said):
    sharing, site, admin = server(tmp_path, "sharing", '[[server_users]]\nname = "home"\n')
    path = tmp_path / "sharing" / "config.toml"
    before = path.read_text(encoding="utf-8")
    refused = admin.post("/users/server/add", content=urlencode({"name": name}), headers=ADMIN)
    assert refused.status_code == 400 and said in refused.text
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("address, allowed", [
    ("http://192.168.1.5:8080", True), ("http://100.64.1.2:8080/pluteus", True), ("http://127.0.0.1:8080", True),     # home network, Tailscale: as they are
    ("https://8.8.8.8", True), ("http://8.8.8.8", False),                                                           # a public address only over https
    ("https://user:pw@8.8.8.8", False), ("ftp://192.168.1.5", False), ("http://192.168.1.5?x=1", False), ("not an address", False)])
def test_addresses_follow_the_rules_of_a_private_address_as_it_is_and_a_public_one_only_over_https(address, allowed):
    if allowed:
        assert linkclient.check_address(address)
    else:
        with pytest.raises(linkclient.LinkError):
            linkclient.check_address(address)


def test_the_real_client_sends_the_key_and_the_body_follows_no_redirect_and_says_when_a_server_is_down():
    """The tests above replace send(); this one runs it against a real local server."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def answer(self):
            seen.append((self.command, self.path, self.headers.get("Authorization"), self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            if self.path.endswith("/moved"):
                self.send_response(302)
                self.send_header("Location", "http://8.8.8.8/")
                self.end_headers()
                return
            data = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_GET = do_POST = answer

        def log_message(self, *args):
            pass
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/pluteus" % httpd.server_port
    try:
        assert linkclient.send(base, "POST", "/link/v1/accept", body={"code": "pli_x"}) == (200, b'{"ok": true}')
        assert linkclient.send(base, "GET", "/link/v1", key="plk_k")[0] == 200
        assert linkclient.send(base, "GET", "/moved")[0] == 302
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert seen == [("POST", "/pluteus/link/v1/accept", None, b'{"code": "pli_x"}'), ("GET", "/pluteus/link/v1", "Bearer plk_k", b""),
                    ("GET", "/pluteus/moved", None, b"")]                                                       # the redirect's target was never asked
    with pytest.raises(linkclient.LinkError, match="cannot be reached"):
        linkclient.send(base, "GET", "/link/v1")
