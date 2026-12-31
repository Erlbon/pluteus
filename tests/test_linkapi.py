"""The /link/v1 API: another pluteus server's key opens it and nothing else, and what it gets is only what that server user was given."""
import http.server
import json
import re
import socket
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, unquote, urlencode

import pytest
from cbz_factory import make_cbz, png
from conftest import basic, wait_until
from epub_factory import make_epub
from starlette.testclient import TestClient
from test_review2_files import _link

from pluteus import linkclient, linkedroutes, linkimport
from pluteus import state as state_module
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


def test_a_link_to_a_folder_inside_an_adult_one_is_adult_too(setup, tmp_path):
    site, _, keys, _ = setup
    deep = tmp_path / "books" / "Adult Shelf" / "Inner"
    deep.mkdir()
    (deep / "deep.epub").write_bytes(b"ADULT")
    _link(deep, tmp_path / "books" / "Kids" / "New")
    listed = site.get("/link/v1/browse/books/Kids", headers=keys["lover"]).json()
    assert listed["adult"] is False and [(e["name"], e["adult"]) for e in listed["entries"]] == [("New", True)]
    assert site.get("/link/v1/browse/books/Kids/New", headers=keys["lover"]).json()["adult"] is True
    assert site.get("/link/v1/dl/books/Kids/New/deep.epub", headers=keys["lover"]).headers["x-pluteus-adult"] == "1"
    assert "x-pluteus-adult" not in site.get("/link/v1/dl/books/plain.txt", headers=keys["lover"]).headers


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


def server(tmp_path, name, extra="", reload_interval=0.0, options=""):
    """A whole pluteus server in its own folder with its own data folder: (app, the site, its admin page). options: more lines for [server]."""
    folder = tmp_path / name
    (folder / "books").mkdir(parents=True)
    (folder / "books" / "a.txt").write_bytes(b"words")
    path = folder / "config.toml"
    path.write_text('[server]\nport = 8080\nadmin_port = 8101\ndata_dir = "%s"\n%s\n[[roots]]\nname = "books"\npath = "%s"\n\n'
                    '[[users]]\nname = "alice"\npassword_hash = "%s"\nroots = ["*"]\nadmin = true\n\n%s'
                    % (str(folder / "data").replace("\\", "/"), options, str(folder / "books").replace("\\", "/"), hash_password("pw-alice", n=2 ** 4), extra),
                    encoding="utf-8", newline="")
    app = create_app(load_config(str(path)), config_path=str(path), reload_interval=reload_interval)
    return app, TestClient(app), TestClient(create_admin_app(app), follow_redirects=False)


def link_to(monkeypatch, sharing_site):
    """The receiving server's outgoing calls go to the sharing server's own test client: two servers in one process (card 88).
    Returns the list of calls made: ("GET", path, the reader named) for a small answer, ("STREAM", path, the headers passed on, the reader named) for a file."""
    calls = []

    def send(address, method, path, key="", body=None, reader=""):
        calls.append((method, path, reader))
        answer = sharing_site.request(method, path, headers={**(bearer(key) if key else {}), **linkclient._reader_header(reader)}, json=body)
        return answer.status_code, answer.content

    def stream(address, path, key, headers=None, reader=""):
        calls.append(("STREAM", path, dict(headers or {}), reader))
        answer = sharing_site.get(path, headers={**bearer(key), **(headers or {}), **linkclient._reader_header(reader)})
        return linkclient.Stream(answer.status_code, dict(answer.headers), (piece for piece in [answer.content]), lambda: None)
    monkeypatch.setattr(linkclient, "send", send)
    monkeypatch.setattr(linkclient, "stream", stream)
    return calls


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


@pytest.mark.parametrize("name, said", [("alice", "same name"), ("Alice", "same name"), ("home", "already exists"), ("two words", "letters, digits"), ("", "needs a name")])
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
    """The tests above replace send() and stream(); this one runs them against a real local server."""
    seen, asked, named = [], [], []

    class Handler(http.server.BaseHTTPRequestHandler):
        def answer(self):
            named.append(self.headers.get("X-Pluteus-Reader"))
            seen.append((self.command, self.path, self.headers.get("Authorization"), self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            if self.path.endswith("/moved"):
                self.send_response(302)
                self.send_header("Location", "http://8.8.8.8/")
                self.end_headers()
                return
            data = b"x" * 150000 if self.path.endswith("/big") else b'{"ok": true}'
            asked.append((self.headers.get("Range"), self.headers.get("Accept-Encoding")))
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
        assert len(linkclient.send(base, "GET", "/big", key="plk_k")[1]) == 150000                              # a folder page is bigger than 64 KB
        got = linkclient.stream(base, "/big", "plk_k", {"range": "bytes=0-9"})
        assert got.status == 200 and got.headers["content-length"] == "150000" and b"".join(got.body) == b"x" * 150000
        got.close()
        who = "Bj\u00f8rn \u00c5lesund/2 100%"                                                                   # any character but a colon: sent as ASCII, percent-encoded
        linkclient.send(base, "GET", "/link/v1", key="plk_k", reader=who)
        linkclient.stream(base, "/link/v1", "plk_k", reader=who).close()
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert seen == [("POST", "/pluteus/link/v1/accept", None, b'{"code": "pli_x"}'), ("GET", "/pluteus/link/v1", "Bearer plk_k", b""),
                    ("GET", "/pluteus/moved", None, b""), ("GET", "/pluteus/big", "Bearer plk_k", b""),
                    ("GET", "/pluteus/big", "Bearer plk_k", b""), ("GET", "/pluteus/link/v1", "Bearer plk_k", b""),
                    ("GET", "/pluteus/link/v1", "Bearer plk_k", b"")]                                           # the redirect's target was never asked
    assert named[:5] == [None] * 5 and named[5] == named[6] == "Bj%C3%B8rn%20%C3%85lesund%2F2%20100%25" and unquote(named[5], errors="strict") == who
    assert asked[-3] == ("bytes=0-9", "identity")                                                                # what the caller asked for goes on, never a compressed answer
    with pytest.raises(linkclient.LinkError, match="cannot be reached"):
        linkclient.send(base, "GET", "/link/v1")


# ---- step 4: a linked server's folders on the receiving server's site ------------------------------------------------------------------
_HASH = hash_password("pw", n=2 ** 4)
USERS = "".join('[[users]]\nname = "%s"\npassword_hash = "%s"\nroots = ["*"]\n%s\n' % (name, _HASH, extra)
                for name, extra in (("reader", ""), ("grownup", "adult = true\n"), ("stranger", "")))


def test_a_server_that_sends_a_byte_now_and_then_is_given_up(monkeypatch):
    monkeypatch.setattr(linkclient, "DEADLINE", 0.5)
    start = {"/headers": b"HTTP/1.1 200 OK\r\nX: ", "/body": b"HTTP/1.1 200 OK\r\nContent-Length: 90000\r\n\r\n"}
    listening = socket.create_server(("127.0.0.1", 0))

    def drip(connection):
        with connection:
            try:
                connection.sendall(start[connection.recv(65536).split()[1].decode()])
                while True:
                    connection.sendall(b"x")
                    time.sleep(0.05)
            except OSError:
                pass                                                                                    # the client hung up

    def serve():
        while True:
            try:
                threading.Thread(target=drip, args=(listening.accept()[0],), daemon=True).start()
            except OSError:
                return
    threading.Thread(target=serve, daemon=True).start()
    base, began = "http://127.0.0.1:%d" % listening.getsockname()[1], time.monotonic()
    try:
        for call in (lambda: linkclient.send(base, "GET", "/headers"), lambda: linkclient.send(base, "GET", "/body"),
                     lambda: linkclient.stream(base, "/headers", "plk_k")):
            with pytest.raises(linkclient.LinkError, match="cannot be reached"):
                call()
        assert 0 < len(b"".join(linkclient.stream(base, "/body", "plk_k").body)) < 90000
    finally:
        listening.close()
    assert time.monotonic() - began < 10


def linked_pair(tmp_path, monkeypatch, options="", sharing_users="", trusted=False, receiving_options=""):
    """(receiving app, its site, its admin page, the sharing site, the calls it makes): the receiving server is linked to the sharing one as
    "Home" with the key of a server user who has the adult right there. Nobody is ticked yet. sharing_users: more [[users]] on the sharing
    server; trusted: that server user is marked as one of its owner's own servers (the receiving server has not ticked its side)."""
    sharing, sharing_site, sharing_admin = server(tmp_path, "sharing", '[[server_users]]\nname = "lover"\nroots = ["books"]\nadult = true\n%s\n%s'
                                                  % ("trusted = true\n" if trusted else "", sharing_users), options=options)
    books = tmp_path / "sharing" / "books"
    make_epub(str(books / "a.epub"), title="The Real Title", authors=("Good Author",))
    make_cbz(books / "c.cbz", [("1.png", png((250, 0, 0))), ("2.png", png((0, 250, 0)))])
    (books / "Adult Shelf").mkdir()
    (books / "Adult Shelf" / ".adult").write_bytes(b"")
    (books / "Adult Shelf" / "secret.epub").write_bytes(b"ADULT" * 10)
    key = accept(sharing_site, invite_for(sharing_admin, "lover")).json()["key"]
    receiving, site, admin = server(tmp_path, "receiving", USERS, options=receiving_options)
    vlt = receiving.state.link_vault()
    receiving.state.state.linked_put("Home", "http://testserver:8080", vlt.seal({"key": key}, "linked", "Home"), vlt.key_id)
    return receiving, site, admin, sharing_site, link_to(monkeypatch, sharing_site)


def tick(admin, name, *users, everyone=False):
    form = [("name", name)] + [("user", u) for u in users] + ([("everyone", "on")] if everyone else [])
    return admin.post("/users/linked/seen", content=urlencode(form), headers=ADMIN)


READER, GROWNUP, STRANGER = basic("reader", "pw"), basic("grownup", "pw"), basic("stranger", "pw")


def test_a_ticked_user_sees_a_linked_servers_folders_and_anyone_else_gets_not_found_even_by_address(tmp_path, monkeypatch):
    receiving, site, admin, _, calls = linked_pair(tmp_path, monkeypatch)
    addresses = ["/linked/Home", "/linked/Home/browse/books", "/linked/Home/dl/books/a.txt", "/linked/Home/read/books/a.epub",
                 "/linked/Home/cbz/books/c.cbz?page=0", "/linked/Home/thumb/books/c.cbz"]
    for who in (READER, STRANGER):                                                                     # nobody is ticked at first
        assert "Linked servers" not in site.get("/", headers=who).text
        assert [site.get(a, headers=who).status_code for a in addresses] == [404] * len(addresses)
    saved = tick(admin, "Home", "reader", "nobody-by-that-name")
    assert saved.status_code == 303 and "linkedseen" in saved.headers["location"]
    assert receiving.state.state.linked_seen_all() == {"Home": {"reader"}}                              # a name that is no user is not kept
    home = site.get("/", headers=READER).text
    assert "Linked servers" in home and "/linked/Home" in home and "not asked since this server started" in home
    assert calls == []                                                                                  # the home page makes no call (118C)
    assert "href='/linked/Home/browse/books'" in site.get("/linked/Home", headers=READER).text
    page = site.get("/linked/Home/browse/books", headers=READER).text
    assert "The Real Title" in page and "Adult Shelf" not in page                                      # the other server's book details arrive; the adult folder does not
    assert "/linked/Home/read/books/a.epub" in page and "/linked/Home/read/books/c.cbz?pages=2" in page   # an EPUB and a comic open in the readers
    assert "href='/linked/Home/dl/books/a.txt'" in page and "/linked/Home/read/books/a.txt" not in page  # anything else downloads
    assert "pl-shelf" not in page and "data-queue" not in page and ">OPDS<" not in page                  # no shelves, no OPDS, no Play all for a linked book
    assert site.get("/linked/Home/dl/books/a.txt", headers=READER).content == b"words"
    assert [site.get(a, headers=STRANGER).status_code for a in addresses] == [404] * len(addresses)
    assert tick(admin, "Home", everyone=True).status_code == 303
    assert site.get("/linked/Home/browse/books", headers=STRANGER).status_code == 200                   # "Everyone" reaches a user who is not ticked
    assert "Linked servers" in site.get("/", headers=STRANGER).text
    assert tick(admin, "Home").status_code == 303
    assert site.get("/linked/Home", headers=READER).status_code == 404                                  # unticked again


def test_a_linked_servers_adult_folders_stay_hidden_from_a_user_without_the_right_also_by_address(tmp_path, monkeypatch):
    receiving, site, admin, _, calls = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader", "grownup")
    assert "Adult Shelf" not in site.get("/linked/Home/browse/books", headers=READER).text
    assert "Adult Shelf" in site.get("/linked/Home/browse/books", headers=GROWNUP).text
    inside, secret = "/linked/Home/browse/books/Adult%20Shelf", "Adult%20Shelf/secret.epub"
    assert site.get(inside, headers=READER).status_code == 404 and site.get(inside, headers=GROWNUP).status_code == 200
    for route in ("dl/books/%s", "read/books/%s", "thumb/books/%s", "cbz/books/%s?page=0"):                # a file in it, by its address
        assert site.get("/linked/Home/" + route % secret, headers=READER).status_code == 404, route
    assert not [c for c in calls if c[0] == "STREAM"]                                                      # the file itself was never asked for
    assert site.get("/linked/Home/dl/books/" + secret, headers=GROWNUP).content == b"ADULT" * 10


def test_a_server_that_does_not_answer_is_said_so_in_words_and_the_home_card_remembers_without_asking(tmp_path, monkeypatch):
    receiving, site, admin, sharing_site, calls = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader")
    assert site.get("/linked/Home", headers=READER).status_code == 200
    assert "answered " in site.get("/", headers=READER).text

    def down(*args, **kwargs):
        raise linkclient.LinkError("testserver cannot be reached (ConnectionRefusedError).")
    monkeypatch.setattr(linkclient, "send", down)
    gone = site.get("/linked/Home/browse/books", headers=READER)
    assert gone.status_code == 503 and "a.txt" not in gone.text                                         # never an empty list
    assert "Not reachable since" in gone.text and "last answered" in gone.text and "tries again each time you open this page" in gone.text
    made = len(calls)
    card = site.get("/", headers=READER).text
    assert "not reachable since" in card and "last answered" in card and len(calls) == made             # remembered, not asked
    for status, said in ((404, "another version of Pluteus"), (401, "revoked at the other end")):
        monkeypatch.setattr(linkclient, "send", lambda *a, _status=status, **k: (_status, b"nope"))
        refused = site.get("/linked/Home", headers=READER)
        assert refused.status_code == 502 and said in refused.text
    link_to(monkeypatch, sharing_site)
    assert site.get("/linked/Home", headers=READER).status_code == 200
    assert "not reachable" not in site.get("/", headers=READER).text


def test_a_linked_server_that_hangs_holds_only_a_few_threads_and_the_own_pages_go_on(tmp_path, monkeypatch):
    receiving, _, admin, _, _ = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader")
    answered, lock, inside, most = threading.Event(), threading.Lock(), [0], [0]

    def hang(*args, **kwargs):
        with lock:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        answered.wait(30)
        with lock:
            inside[0] -= 1
        raise linkclient.LinkError("testserver cannot be reached (TimeoutError).")
    monkeypatch.setattr(linkclient, "send", hang)
    with TestClient(receiving) as site, ThreadPoolExecutor(60) as many:                                 # one event loop for all of them, as in a real server
        try:
            slow = [many.submit(site.get, "/linked/Home/dl/books/a.txt", headers=READER) for _ in range(50)]
            assert wait_until(lambda: inside[0] == linkedroutes.AT_ONCE)
            assert many.submit(site.get, "/browse/books", headers=READER).result(timeout=10).status_code == 200
        finally:
            answered.set()
        assert {f.result().status_code for f in slow} == {503} and most[0] == linkedroutes.AT_ONCE


def test_an_odd_answer_is_said_so_in_words_and_never_an_error_of_this_server(tmp_path, monkeypatch):
    _, site, admin, _, _ = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader")
    odd = [b"[" * 200000, b'{"entries": [], "page": Infinity, "pages": 1, "total": 0}']
    for body in odd:
        monkeypatch.setattr(linkclient, "send", lambda *a, _body=body, **k: (200, _body))
        got = site.get("/linked/Home/browse/books", headers=READER)
        assert got.status_code == 502 and "did not answer like a Pluteus link server" in got.text
    half = b'{"entries": [{"name": "\\ud800"}, {"name": "ok.txt", "display": "x\\ud800"}], "page": 1, "pages": 1, "total": 2}'
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: (200, half))
    got = site.get("/linked/Home/browse/books", headers=READER)
    assert got.status_code == 200 and "ok.txt" in got.text                                              # half a character in a name: that one is left out
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: (200, b'{"key": "plk_abcdefgh\\r\\nX: y"}'))
    with pytest.raises(linkclient.LinkError, match="did not answer like"):                              # a key goes into a header: no line break
        linkclient.accept("http://testserver:8080", "pli_x")


def test_odd_input_from_another_server_is_refused_in_words(setup):
    site, _, keys, _ = setup
    for body in (b'{"code": "\\ud800"}', b"[" * 1000):
        assert site.post("/link/v1/accept", content=body).status_code == 403


def test_a_file_a_link_leads_to_in_an_adult_folder_is_not_passed_on_without_the_right(tmp_path, monkeypatch):
    _, site, admin, _, _ = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader", "grownup")
    real = linkclient.stream

    def marked(*args, **kwargs):                                                                        # a file link needs a special right on Windows
        got = real(*args, **kwargs)
        got.headers["x-pluteus-adult"] = "1"
        return got
    monkeypatch.setattr(linkclient, "stream", marked)
    assert site.get("/linked/Home/dl/books/a.txt", headers=READER).status_code == 404
    assert site.get("/linked/Home/dl/books/a.txt", headers=GROWNUP).status_code == 200


def test_a_download_streams_through_with_range_and_takes_only_safe_headers_from_the_other_server(tmp_path, monkeypatch):
    receiving, site, admin, sharing_site, calls = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader")
    address = "/linked/Home/dl/books/a.txt"
    whole = site.get(address, headers=READER)
    assert whole.status_code == 200 and whole.content == b"words" and whole.headers["accept-ranges"] == "bytes"
    assert whole.headers["content-type"] == "application/octet-stream" and whole.headers["content-disposition"].startswith('attachment; filename="a.txt"')
    part = site.get(address, headers={**READER, "Range": "bytes=1-2"})
    assert part.status_code == 206 and part.content == b"or" and part.headers["content-range"] == "bytes 1-2/5"
    assert site.get(address, headers={**READER, "If-None-Match": whole.headers["etag"]}).status_code == 304
    assert site.get(address, headers={**READER, "Range": "bytes=99-"}).status_code == 416
    passed = [c[2] for c in calls if c[0] == "STREAM" and c[1].endswith("a.txt")]
    assert passed[1] == {"range": "bytes=1-2"} and set(passed[2]) == {"if-none-match"} and passed[0] == {}   # only these are passed on, and only when sent
    real = linkclient.stream

    def lying(*args, **kwargs):
        got = real(*args, **kwargs)
        got.headers.update({"content-type": "text/html", "content-disposition": "inline", "set-cookie": "a=b", "location": "http://elsewhere.invalid/"})
        return got
    monkeypatch.setattr(linkclient, "stream", lying)
    lied = site.get(address, headers=READER)
    assert lied.headers["content-type"] == "application/octet-stream" and lied.headers["content-disposition"].startswith("attachment")
    assert "set-cookie" not in lied.headers and "location" not in lied.headers and lied.headers["x-content-type-options"] == "nosniff"


def test_a_cover_passes_through_with_its_etag_and_a_304_and_covers_show_only_when_the_other_server_makes_them(tmp_path, monkeypatch):
    receiving, site, admin, _, calls = linked_pair(tmp_path, monkeypatch, options="thumbnails = true\n")
    tick(admin, "Home", "reader")
    address = "/linked/Home/thumb/books/c.cbz?w=160"
    cover = site.get(address, headers=READER)
    assert cover.status_code == 200 and cover.headers["content-type"].startswith("image/") and cover.headers["cache-control"] == "private, max-age=86400"
    assert site.get(address, headers={**READER, "If-None-Match": cover.headers["etag"]}).status_code == 304
    assert "Covers" in site.get("/linked/Home/browse/books", headers=READER).text
    assert "/linked/Home/thumb/books/c.cbz?w=320" in site.get("/linked/Home/browse/books?view=grid", headers=READER).text
    receiving, site, admin, _, calls = linked_pair(tmp_path / "plain", monkeypatch)                          # a server with thumbnails off
    tick(admin, "Home", "reader")
    plain = site.get("/linked/Home/browse/books?view=grid", headers=READER).text
    assert "Covers" not in plain and "thumb/books" not in plain


def test_the_readers_open_a_linked_epub_and_comic_from_the_other_servers_files(tmp_path, monkeypatch):
    receiving, site, admin, _, calls = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader")
    book = site.get("/linked/Home/read/books/a.epub", headers=READER).text
    assert "data-book='/linked/Home/dl/books/a.epub'" in book and "data-progress='/linked/Home/api/progress/books/a.epub'" in book
    comic = site.get("/linked/Home/read/books/c.cbz?pages=2", headers=READER).text
    assert "data-pages='/linked/Home/cbz/books/c.cbz'" in comic and "data-count='2'" in comic
    assert site.get("/linked/Home/cbz/books/c.cbz?page=1", headers=READER).content == png((0, 250, 0))
    assert site.get("/linked/Home/read/books/c.cbz", headers=READER).status_code == 422                  # a comic whose page count is not known
    assert site.get("/linked/Home/read/books/a.txt", headers=READER).status_code == 404                  # no reader for it
    assert site.get("/linked/Home/cbz/books/c.cbz?page=x", headers=READER).status_code == 400


# ---- step 4b: the place in a linked book is kept on the receiving server ---------------------------------------------------------------
def save_place(site, who, path, locator, percent):
    return site.put("/linked/Home/api/progress/books/" + path, json={"locator": locator, "percent": percent}, headers={**who, **ORIGIN})


def place(site, who, path):
    return site.get("/linked/Home/api/progress/books/" + path, headers=who)


def test_the_place_in_a_linked_book_is_kept_here_and_the_home_page_lists_it_without_a_call_even_when_the_server_is_down(tmp_path, monkeypatch):
    receiving, site, admin, _, calls = linked_pair(tmp_path, monkeypatch)
    tick(admin, "Home", "reader", "grownup")
    make_epub(str(tmp_path / "receiving" / "books" / "mine.epub"), title="Mine")
    assert save_place(site, READER, "c.cbz", "page:0", 0.5).status_code == 404                            # only a book this user opened has a place
    assert site.get("/linked/Home/read/books/c.cbz?pages=2", headers=READER).status_code == 200
    assert place(site, READER, "c.cbz").json() == {} and "c.cbz" not in site.get("/", headers=READER).text   # opened, nothing saved yet
    made = len(calls)
    assert save_place(site, READER, "c.cbz", "page:0", 0.5).status_code == 200
    assert place(site, READER, "c.cbz").json()["locator"] == "page:0"
    assert site.put("/api/progress/books/mine.epub", json={"locator": "cfi", "percent": 0.3}, headers={**READER, **ORIGIN}).status_code == 200
    assert len(calls) == made                                                                             # the other server is not told

    def down(*args, **kwargs):
        raise linkclient.LinkError("testserver cannot be reached (ConnectionRefusedError).")
    monkeypatch.setattr(linkclient, "send", down)
    home = site.get("/", headers=READER)
    link = "/linked/Home/read/books/c.cbz?pages=2"
    assert home.status_code == 200 and "href='%s'" % link in home.text and "Home / books" in home.text and "50%" in home.text
    assert home.text.index("/read/books/mine.epub") < home.text.index(link)                               # among this server's own books, the newest first
    assert save_place(site, READER, "c.cbz", "page:0", 0.6).status_code == 200 and len(calls) == made       # reading on while it is down keeps the place
    tapped = site.get(link, headers=READER)
    assert tapped.status_code == 503 and "Not reachable since" in tapped.text and "href='/'" in tapped.text
    assert place(site, GROWNUP, "c.cbz").status_code == 404 and link not in site.get("/", headers=GROWNUP).text   # each user has their own
    assert site.post("/linked/Home/dismiss/books/c.cbz", headers={**READER, **ORIGIN}, follow_redirects=False).status_code == 303
    assert link not in site.get("/", headers=READER).text and place(site, READER, "c.cbz").json()["percent"] == 0.6   # off the list, the place is kept
    save_place(site, READER, "c.cbz", "page:0", 0.7)
    assert link in site.get("/", headers=READER).text
    save_place(site, READER, "c.cbz", "page:1", 1)
    assert link not in site.get("/", headers=READER).text                                                 # finished


def test_a_user_who_is_unticked_or_has_not_the_adult_right_neither_sees_nor_writes_a_place_in_a_linked_book(tmp_path, monkeypatch):
    receiving, site, admin, sharing_site, _ = linked_pair(tmp_path, monkeypatch)
    state = receiving.state.state
    tick(admin, "Home", "reader", "grownup")
    secret = "Adult%20Shelf/secret.epub"
    assert site.get("/linked/Home/read/books/" + secret, headers=READER).status_code == 404
    assert save_place(site, READER, secret, "cfi", 0.4).status_code == 404 and place(site, READER, secret).status_code == 404
    for who, path in ((READER, "a.epub"), (GROWNUP, secret)):
        assert site.get("/linked/Home/read/books/" + path, headers=who).status_code == 200
        assert save_place(site, who, path, "cfi", 0.4).status_code == 200
    assert "secret" in site.get("/", headers=GROWNUP).text and "secret" not in site.get("/", headers=READER).text
    config = tmp_path / "receiving" / "config.toml"
    config.write_text(config.read_text(encoding="utf-8").replace("adult = true\n", ""), encoding="utf-8")   # the right is taken away
    assert "secret" not in site.get("/", headers=GROWNUP).text
    assert place(site, GROWNUP, secret).status_code == 404 and save_place(site, GROWNUP, secret, "cfi", 0.5).status_code == 404
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: (200, b'{"adult": true}'))                    # the other server marks the folder later
    assert site.get("/linked/Home/read/books/a.epub", headers=READER).status_code == 404
    assert "read/books/a.epub" not in site.get("/", headers=READER).text                                  # the title went when the mark was seen
    link_to(monkeypatch, sharing_site)
    assert site.get("/linked/Home/read/books/a.epub", headers=READER).status_code == 200
    assert "read/books/a.epub" in site.get("/", headers=READER).text
    tick(admin, "Home", "grownup")                                                                        # the reader is not ticked any more
    assert "/linked/" not in site.get("/", headers=READER).text
    assert place(site, READER, "a.epub").status_code == 404 and save_place(site, READER, "a.epub", "cfi", 0.9).status_code == 404
    assert site.post("/linked/Home/dismiss/books/a.epub", headers={**READER, **ORIGIN}).status_code == 404
    tick(admin, "Home", "reader")
    assert place(site, READER, "a.epub").json()["percent"] == 0.4                                         # ticked again: the place was only hidden
    admin.post("/users/linked/remove", content="name=Home", headers=ADMIN)
    assert state._one("SELECT COUNT(*) FROM linkedprogress")[0] == 0                                       # the places go with the link


def test_the_ticks_are_kept_with_the_link_and_go_with_it(tmp_path, monkeypatch):
    receiving, site, admin, _, _ = linked_pair(tmp_path, monkeypatch)
    state = receiving.state.state
    assert "Seen by" in admin.get("/users", headers=basic("alice", "pw-alice")).text
    tick(admin, "Home", "grownup", everyone=True)
    page = admin.get("/users", headers=basic("alice", "pw-alice")).text
    assert "name='everyone' checked" in page and "value='grownup' checked" in page and "value='reader' checked" not in page
    assert tick(admin, "Nowhere", "reader").status_code == 400 and state.linked_seen_all() == {"Home": {"grownup", state.EVERYONE}}
    admin.post("/users/linked/remove", content="name=Home", headers=ADMIN)
    assert state.linked_seen_all() == {} and state.linked_names_for("grownup") == []
    vlt = receiving.state.link_vault()
    state.linked_put("Home", "http://testserver:8080", vlt.seal({"key": "plk_x"}, "linked", "Home"), vlt.key_id)      # linked again under the same name
    assert site.get("/linked/Home", headers=GROWNUP).status_code == 404                                    # nobody is ticked for the new link


# ---- step 5: a trusted link names the reader (cards 126-129) ------------------------------------------------------------------------------
def as_reader(key, name):
    return {**key, "X-Pluteus-Reader": quote(name, safe="")}


def own_sharing(tmp_path, link='roots = ["books", "comics"]\nadult = true\ntrusted = true\n'):
    """A sharing server with the users alice (an administrator, no adult right), bob (books only, no adult right) and cara (every library, adult
    right), and the server user "own" as `link` says. Returns (the site, the config file, the link key as a header). In books: Kids, Adult Shelf
    (.adult), Staff (.private, names nobody), Club (.private, names bob) and a film."""
    (tmp_path / "sharing" / "comics").mkdir(parents=True)
    users = "".join('[[users]]\nname = "%s"\npassword_hash = "%s"\nroots = [%s]\n%s\n' % (name, _HASH, roots, more)
                    for name, roots, more in (("bob", '"books"', ""), ("cara", '"*"', "adult = true\n")))
    app, site, _ = server(tmp_path, "sharing", '%s[[roots]]\nname = "comics"\npath = "%s"\n\n[[server_users]]\nname = "own"\n%s'
                          % (users, str(tmp_path / "sharing" / "comics").replace("\\", "/"), link))
    books = tmp_path / "sharing" / "books"
    for folder, marker in (("Kids", None), ("Adult Shelf", (".adult", b"")), ("Staff", (".private", b"")), ("Club", (".private", b"bob\n"))):
        (books / folder).mkdir()
        (books / folder / "f.txt").write_bytes(folder.encode())
        if marker:
            (books / folder / marker[0]).write_bytes(marker[1])
    (books / "film.mp4").write_bytes(b"FILM")
    (tmp_path / "sharing" / "comics" / "c.txt").write_bytes(b"comic")
    return site, tmp_path / "sharing" / "config.toml", bearer(app.state.state.make_link_key("own"))


def test_a_trusted_link_answers_as_the_named_user_limited_by_the_link_as_well_and_an_administrator_reads_as_an_ordinary_user(tmp_path):
    site, _, key = own_sharing(tmp_path)

    def listing(who, library="books", folder=""):
        got = site.get("/link/v1/browse/%s%s" % (library, folder), headers=as_reader(key, who) if who else key)
        return got.status_code, names(got) if got.status_code == 200 else []
    status, guest = listing("")
    assert status == 200 and {"Kids", "Adult Shelf"} <= set(guest) and not {"Staff", "Club"} & set(guest)          # no name: the guest the link always was
    status, bob = listing("bob")
    assert "Kids" in bob and "Adult Shelf" not in bob                          # the link may see adult folders, bob may not: the narrower of the two
    assert "Club" in bob and "Staff" not in bob                                # .private opens for a user it names, and for nobody else
    assert listing("bob", "comics")[0] == 404 and listing("bob", folder="/Adult%20Shelf")[0] == 404                # the link has comics, bob has not
    assert site.get("/link/v1/dl/books/Club/f.txt", headers=as_reader(key, "bob")).content == b"Club"
    assert site.get("/link/v1", headers=as_reader(key, "bob")).json()["libraries"] == [{"name": "books", "adult": False}]
    status, cara = listing("cara")
    assert "Adult Shelf" in cara and "Club" not in cara and listing("cara", "comics")[0] == 200
    assert "film.mp4" not in cara and site.get("/link/v1/dl/books/film.mp4", headers=as_reader(key, "cara")).status_code == 404   # video stays the link's switch
    status, alice = listing("alice")
    assert "Kids" in alice and not {"Staff", "Club"} & set(alice)               # an administrator reads as an ordinary user
    assert site.get("/link/v1/dl/books/Staff/f.txt", headers=as_reader(key, "alice")).status_code == 404
    narrow, _, narrow_key = own_sharing(tmp_path / "narrow", link='roots = ["books"]\ntrusted = true\n')          # the other way round: the link is the narrow one
    seen = narrow.get("/link/v1/browse/books", headers=as_reader(narrow_key, "cara"))
    assert "Kids" in names(seen) and "Adult Shelf" not in names(seen)           # cara may, the link may not
    assert narrow.get("/link/v1/browse/comics", headers=as_reader(narrow_key, "cara")).status_code == 404


def test_a_name_that_is_no_user_or_sent_on_a_link_that_is_not_trusted_is_refused_and_never_read_as_the_guest_and_the_key_writes_nothing(tmp_path):
    site, config, key = own_sharing(tmp_path)
    for raw in ("ghost", "Bob", "%ff", "", "bob%3Ax", "bob%00", "bob%20"):         # unknown, another letter case, not UTF-8, empty, a colon, odd characters
        for address in ("/link/v1", "/link/v1/browse/books", "/link/v1/dl/books/Kids/f.txt"):
            refused = site.get(address, headers={**key, "X-Pluteus-Reader": raw})
            assert refused.status_code == 403 and refused.json()["reason"] == "no-user" and "Kids" not in refused.text, (raw, address)
    assert site.get("/link/v1/browse/books", headers=as_reader(key, "bob")).status_code == 200
    config.write_text(config.read_text(encoding="utf-8").replace('[[users]]\nname = "bob"\n', '[[users]]\nname = "bobby"\n'), encoding="utf-8", newline="")
    site.get("/link/v1", headers=key)                                                       # any request notices the changed file
    gone = site.get("/link/v1/browse/books", headers=as_reader(key, "bob"))
    assert gone.status_code == 403 and gone.json()["reason"] == "no-user"                   # a user removed here stops at once (106A)
    plain, _, plain_key = own_sharing(tmp_path / "plain", link='roots = ["books", "comics"]\nadult = true\n')          # a guest link: not marked as trusted
    for who in ("cara", "ghost"):
        refused = plain.get("/link/v1/browse/books", headers=as_reader(plain_key, who))
        assert refused.status_code == 403 and refused.json()["reason"] == "not-trusted"      # a user or not: a guest link is never told a name
    assert plain.get("/link/v1/browse/books", headers=plain_key).status_code == 200
    for method, address in (("PUT", "/link/v1/dl/books/new.txt"), ("POST", "/link/v1/browse/books"), ("DELETE", "/link/v1/dl/books/Kids/f.txt")):
        assert plain.request(method, address, headers={**as_reader(plain_key, "cara"), **ORIGIN}, content=b"x").status_code in (403, 405), (method, address)
        assert site.request(method, address, headers={**as_reader(key, "cara"), **ORIGIN}, content=b"x").status_code == 405, (method, address)
    assert site.put("/api/progress/books/Kids/f.txt", json={"locator": "x", "percent": 0.5}, headers={**as_reader(key, "cara"), **ORIGIN}).status_code == 401
    assert not (tmp_path / "sharing" / "books" / "new.txt").exists() and (tmp_path / "sharing" / "books" / "Kids" / "f.txt").exists()


SHARING_READERS = ('[[users]]\nname = "reader"\npassword_hash = "%s"\nroots = ["books"]\nadult = true\n\n'
                   '[[users]]\nname = "grownup"\npassword_hash = "%s"\nroots = ["*"]\n' % (_HASH, _HASH))     # on Home; here reader has no adult right, grownup has


def test_a_link_marked_on_both_sides_reads_as_the_user_of_the_same_name_and_one_mark_alone_changes_nothing_but_words(tmp_path, monkeypatch):
    receiving, site, admin, _, calls = linked_pair(tmp_path, monkeypatch, sharing_users=SHARING_READERS, trusted=True)
    home_config = tmp_path / "sharing" / "config.toml"
    tick(admin, "Home", "reader", "grownup", "stranger")
    assert "Adult Shelf" in site.get("/linked/Home/browse/books", headers=GROWNUP).text and calls[-1][2] == ""     # marked on Home only: still the guest link
    assert admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN).status_code == 303
    page = site.get("/linked/Home/browse/books", headers=GROWNUP)                           # marked on both: grownup reads as grownup
    assert page.status_code == 200 and calls[-1][2] == "grownup" and "a.epub" in page.text
    assert "Adult Shelf" not in page.text                                                   # grownup may here, but not on Home: the narrower of the two
    assert site.get("/linked/Home/browse/books/Adult%20Shelf", headers=GROWNUP).status_code == 404
    assert site.get("/linked/Home/dl/books/Adult%20Shelf/secret.epub", headers=GROWNUP).status_code == 404
    page = site.get("/linked/Home/browse/books", headers=READER)
    assert "a.epub" in page.text and "Adult Shelf" not in page.text                          # reader may on Home, but not here
    assert site.get("/linked/Home/dl/books/a.txt", headers=READER).content == b"words" and calls[-1][3] == "reader"
    home_config.write_text(home_config.read_text(encoding="utf-8").replace('name = "grownup"\n', 'name = "grownup"\nadult = true\n'), encoding="utf-8", newline="")
    assert "Adult Shelf" in site.get("/linked/Home/browse/books", headers=GROWNUP).text      # the right is given on Home: in force at once
    for address in ("/linked/Home", "/linked/Home/browse/books", "/linked/Home/read/books/a.epub", "/linked/Home/dl/books/a.txt", "/linked/Home/cbz/books/c.cbz?page=0"):
        refused = site.get(address, headers=STRANGER)                                       # no user of that name on Home: said so, nothing shown
        assert refused.status_code == 403 and "Home has no user named stranger" in refused.text and "a.epub" not in refused.text, address
    assert site.get("/linked/Home/read/books/a.epub", headers=READER).status_code == 200 and calls[-1][2] == "reader"
    assert save_place(site, READER, "a.epub", "cfi", 0.5).status_code == 200 and calls[-1][:3] == ("PUT", "/link/v1/progress/books/a.epub", "reader")
    home_config.write_text(home_config.read_text(encoding="utf-8").replace('name = "reader"\n', 'name = "readerx"\n'), encoding="utf-8", newline="")
    gone = site.get("/linked/Home/browse/books", headers=READER)                              # removed on Home: refused, never the guest's view
    assert gone.status_code == 403 and "Home has no user named reader." in gone.text and "a.epub" not in gone.text
    home_config.write_text(home_config.read_text(encoding="utf-8").replace("trusted = true\n", ""), encoding="utf-8", newline="")
    unmarked = site.get("/linked/Home/browse/books", headers=GROWNUP)                         # Home takes its mark away: this side says so and shows nothing
    assert unmarked.status_code == 403 and "has not marked this link as one of its own" in unmarked.text and "a.epub" not in unmarked.text
    assert site.get("/linked/Home/dl/books/a.txt", headers=GROWNUP).status_code == 403
    admin.post("/users/linked/trust", content="name=Home", headers=ADMIN)                     # this side takes its tick away: the guest link again
    assert "a.epub" in site.get("/linked/Home/browse/books", headers=GROWNUP).text and calls[-1][2] == ""


def test_someone_who_signed_in_nowhere_is_never_named_on_a_trusted_link(tmp_path, monkeypatch):
    receiving, site, admin, _, calls = linked_pair(tmp_path, monkeypatch, sharing_users=SHARING_READERS, trusted=True,
                                                   receiving_options='anonymous_user = "reader"\n')
    tick(admin, "Home", "reader", "grownup")
    admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    assert site.get("/linked/Home/browse/books").status_code == 200 and calls[-1][2] == ""                  # nobody signed in: the guest, not "reader"
    assert site.get("/linked/Home/browse/books", headers=GROWNUP).status_code == 200 and calls[-1][2] == "grownup"


def test_each_server_ticks_its_own_mark_which_goes_into_the_file_or_the_database_and_a_new_link_starts_without_it(tmp_path):
    sharing, _, sharing_admin = server(tmp_path, "sharing", '# my note\n[[server_users]]\nname = "home"\nroots = ["books"]\n')
    path = tmp_path / "sharing" / "config.toml"
    on = sharing_admin.post("/users/server/trusted", content="name=home&trusted=on", headers=ADMIN)
    assert on.status_code == 303 and "servertrust" in on.headers["location"]
    assert '# my note\n[[server_users]]\nname = "home"\nroots = ["books"]\ntrusted = true' in path.read_text(encoding="utf-8")
    assert sharing.state.link_users["now"]["home"].trusted is True                                          # in force at once
    assert "name='trusted' checked" in sharing_admin.get("/users", headers=basic("alice", "pw-alice")).text
    sharing_admin.post("/users/server/trusted", content="name=home", headers=ADMIN)
    assert path.read_text(encoding="utf-8").endswith('roots = ["books"]\n') and sharing.state.link_users["now"]["home"].trusted is False
    before = path.read_text(encoding="utf-8")
    assert sharing_admin.post("/users/server/trusted", content="name=nobody&trusted=on", headers=ADMIN).status_code == 400 and path.read_text(encoding="utf-8") == before
    sharing_admin.post("/users/server/add", content=urlencode([("name", "own"), ("root", "books"), ("trusted", "on")]), headers=ADMIN)
    assert sharing.state.link_users["now"]["own"].trusted is True and 'name = "own"\nroots = ["books"]\ntrusted = true' in path.read_text(encoding="utf-8")
    receiving, _, admin = server(tmp_path, "receiving")
    state = receiving.state.state
    vlt = receiving.state.link_vault()

    def link() -> None:
        state.linked_put("Home", "http://testserver:8080", vlt.seal({"key": "plk_x"}, "linked", "Home"), vlt.key_id)
    link()
    assert admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN).status_code == 303 and state.linked_trusted() == {"Home"}
    assert "name='trusted' checked" in admin.get("/users", headers=basic("alice", "pw-alice")).text
    assert admin.post("/users/linked/trust", content="name=Nowhere&trusted=on", headers=ADMIN).status_code == 400
    link()                                                                                                  # linked again under the same name: a new server, so the tick is given again
    assert state.linked_trusted() == set()
    admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    admin.post("/users/linked/remove", content="name=Home", headers=ADMIN)
    assert state.linked_trusted() == set()


def test_a_state_database_made_before_the_trust_tick_opens_with_its_rows(tmp_path):
    old = state_module.SCHEMA.replace("CREATE TABLE IF NOT EXISTS linkedtrust (name TEXT PRIMARY KEY);\n", "")
    assert old != state_module.SCHEMA
    db = sqlite3.connect(str(tmp_path / "state.sqlite3"))
    db.executescript(old)
    db.execute("INSERT INTO linkedservers VALUES ('Home', 'http://home:8080', x'00', 'k', 1.0)")
    db.execute("INSERT INTO linkedseen VALUES ('Home', 'reader')")
    db.commit()
    db.close()
    state = StateDB(str(tmp_path))
    assert list(state.linked_list()) == ["Home"] and state.linked_seen_all() == {"Home": {"reader"}} and state.linked_trusted() == set()
    state.linked_trust_set("Home", True)
    assert state.linked_trusted() == {"Home"}


# ---- step 5b: the place goes to the server that owns the book (cards 130A, 131B, 132A) -------------------------------------------------------
def own_pair(tmp_path, monkeypatch, trusted_here=True):
    """(receiving app, its site, its admin page, the sharing site, the calls): both sides have marked the link as one of their own, "reader" and
    "grownup" are ticked, and each of them has a user of that name on Home. trusted_here=False leaves this side's tick off (a guest link)."""
    made = linked_pair(tmp_path, monkeypatch, sharing_users=SHARING_READERS, trusted=True)
    tick(made[2], "Home", "reader", "grownup")
    if trusted_here:
        made[2].post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    return made


def age(db, table, seconds):
    db._write("UPDATE %s SET updated=updated-?" % table, (seconds,))


def test_a_place_saved_on_a_trusted_link_lands_on_the_server_that_owns_the_book_and_the_newer_of_two_places_is_the_one_a_reader_gets(tmp_path, monkeypatch):
    receiving, site, admin, home, calls = own_pair(tmp_path, monkeypatch)
    here, there = receiving.state.state, home.app.state.state
    assert site.get("/linked/Home/read/books/a.epub", headers=READER).status_code == 200
    assert save_place(site, READER, "a.epub", "cfi:1", 0.3).status_code == 200
    kept = here.linked_place("reader", "Home", "books", "a.epub", True)
    assert there.get_progress("reader", "books", "a.epub") == {"locator": "cfi:1", "percent": 0.3, "updated": kept["updated"]}     # under the reader's own name
    assert there.get_progress("grownup", "books", "a.epub") is None and there.get_progress("lover", "books", "a.epub") is None
    made = len(calls)
    assert "read/books/a.epub" in site.get("/", headers=READER).text and len(calls) == made             # "Continue reading": this copy, no call (130A)
    age(here, "linkedprogress", 100)                                                                    # someone reads on Home itself, later
    there.put_progress("reader", "books", "a.epub", "cfi:9", 0.9)
    assert place(site, READER, "a.epub").json()["locator"] == "cfi:9"                                    # the newer one is given ...
    assert here.linked_place("reader", "Home", "books", "a.epub", True)["locator"] == "cfi:9" and "90%" in site.get("/", headers=READER).text   # ... and kept here
    there.shelf_add("reader", "next", "books", "a.epub", False)
    assert save_place(site, READER, "a.epub", "cfi:end", 1).status_code == 200
    assert there.get_progress("reader", "books", "a.epub")["locator"] == "cfi:end" and there.shelf_list("reader", "next") == []   # a finished book leaves "Read next" there
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: (200, b'{"locator": "evil", "percent": 7, "updated": %d}' % (time.time() + 5)))
    assert place(site, READER, "a.epub").json()["locator"] == "cfi:end"                                  # what comes back is checked: percent 7 is no place
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: (200, b'{"locator": "far", "percent": 0.5, "updated": %d}' % (time.time() + 86400)))
    got = place(site, READER, "a.epub").json()
    assert got["locator"] == "far" and got["updated"] <= time.time()                                     # a time in the future over there counts as now


def test_the_link_key_writes_only_the_named_readers_place_in_a_book_that_reader_may_open_and_the_one_saved_last_wins(tmp_path):
    site, config, key = own_sharing(tmp_path)
    owned = site.app.state.state
    (tmp_path / "sharing" / "comics" / "c.epub").write_bytes(b"x")
    (tmp_path / "sharing" / "books" / "Kids" / "g.txt").write_bytes(b"g")

    def put(who, path, headers=None, **body):
        return site.put("/link/v1/progress/" + path, json={"locator": "cfi", "percent": 0.5, "updated": time.time(), **body},
                        headers={**(headers or as_reader(key, who)), **ORIGIN})

    def rows() -> int:
        return owned._one("SELECT COUNT(*) FROM progress")[0]
    assert put("bob", "books/Kids/f.txt").json() == {"ok": True, "stored": True} and owned.get_progress("bob", "books", "Kids/f.txt")["locator"] == "cfi"
    assert site.get("/link/v1/progress/books/Kids/f.txt", headers=as_reader(key, "bob")).json()["percent"] == 0.5
    assert site.get("/link/v1/progress/books/Kids/f.txt", headers=as_reader(key, "cara")).json() == {}      # another user's place is not there to read
    assert put("", "books/Kids/f.txt", headers=key).json()["reason"] == "no-reader" and rows() == 1          # the link that names nobody has no place
    assert put("ghost", "books/Kids/f.txt").json()["reason"] == "no-user" and rows() == 1
    plain, _, plain_key = own_sharing(tmp_path / "plain", link='roots = ["books", "comics"]\nadult = true\n')
    assert plain.put("/link/v1/progress/books/Kids/f.txt", json={"locator": "x", "percent": 0.1, "updated": time.time()},
                     headers={**as_reader(plain_key, "cara"), **ORIGIN}).json()["reason"] == "not-trusted"
    assert plain.app.state.state._one("SELECT COUNT(*) FROM progress")[0] == 0                                # a guest link writes nothing
    for who, path in (("bob", "books/Adult%20Shelf/f.txt"), ("bob", "comics/c.epub"), ("bob", "books/Staff/f.txt"), ("bob", "books/film.mp4"),
                      ("alice", "books/Staff/f.txt"), ("cara", "books/Staff/f.txt"), ("bob", "books/Kids/missing.txt"), ("bob", "books/Kids")):
        assert put(who, path).status_code == 404, (who, path)                                              # not a book that reader may open here
    assert rows() == 1 and put("bob", "books/Club/f.txt").status_code == 200 and put("cara", "books/Adult%20Shelf/f.txt").status_code == 200 and rows() == 3
    for bad in ({"locator": ""}, {"locator": "x" * 2049}, {"percent": 10 ** 400}, {"percent": "no"}, {"updated": "no"}, {"updated": 0}):
        assert put("bob", "books/Kids/f.txt", **bad).status_code == 400, bad
    for raw in (b'{"locator": "x", "percent": NaN, "updated": 1}', b'{"locator": "\\ud800", "percent": 0.5, "updated": 1}', b"[" * 8000):
        assert site.put("/link/v1/progress/books/Kids/f.txt", content=raw,
                        headers={**as_reader(key, "bob"), **ORIGIN, "Content-Type": "application/json"}).status_code == 400, raw[:60]
    assert site.put("/link/v1/progress/books/Kids/f.txt", content=b"x", headers={**as_reader(key, "bob"), **ORIGIN}).status_code == 415
    for method in ("POST", "DELETE"):
        assert site.request(method, "/link/v1/progress/books/Kids/f.txt", headers={**as_reader(key, "bob"), **ORIGIN}).status_code == 405
    now = time.time()
    assert put("bob", "books/Kids/g.txt", locator="newer", updated=now - 10).json()["stored"] is True
    assert put("bob", "books/Kids/g.txt", locator="older", updated=now - 100).json()["stored"] is False       # the one saved last wins
    assert owned.get_progress("bob", "books", "Kids/g.txt")["locator"] == "newer"
    assert put("bob", "books/Kids/g.txt", locator="future", updated=now + 86400).json()["stored"] is True      # a clock that runs ahead counts as now
    assert now <= owned.get_progress("bob", "books", "Kids/g.txt")["updated"] <= time.time()


def test_a_place_saved_while_the_other_server_was_out_goes_over_by_itself_when_it_answers_again_and_nothing_else_is_sent(tmp_path, monkeypatch):
    monkeypatch.setattr(linkedroutes, "RETRY_AFTER", 0.05)
    receiving, site, admin, home, calls = own_pair(tmp_path, monkeypatch, trusted_here=False)
    here, there = receiving.state.state, home.app.state.state
    assert site.get("/linked/Home/read/books/c.cbz?pages=2", headers=READER).status_code == 200
    assert save_place(site, READER, "c.cbz", "page:1", 0.5).status_code == 200                              # saved on the guest link, before it was trusted
    admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    assert site.get("/linked/Home/read/books/a.epub", headers=READER).status_code == 200
    working = linkclient.send

    def out(*args, **kwargs):
        raise linkclient.LinkError("testserver cannot be reached (ConnectionRefusedError).")
    monkeypatch.setattr(linkclient, "send", out)
    assert save_place(site, READER, "a.epub", "cfi:2", 0.2).status_code == 200 and save_place(site, READER, "a.epub", "cfi:3", 0.3).status_code == 200
    assert [r["locator"] for r in here.linked_waiting(10)] == ["cfi:3"] and there.get_progress("reader", "books", "a.epub") is None
    assert "read/books/a.epub" in site.get("/", headers=READER).text                                        # reading on and "Continue reading" do not need it
    monkeypatch.setattr(linkclient, "send", working)
    for _ in range(100):
        if not here.linked_waiting(10) and not [t for t in threading.enumerate() if t.name == "pluteus-linked-places"]:
            break
        time.sleep(0.05)
    assert there.get_progress("reader", "books", "a.epub")["locator"] == "cfi:3"                            # the last one, soon after the server answered
    assert there.get_progress("reader", "books", "c.cbz") is None                                            # saved before the link was trusted: not sent by itself
    monkeypatch.setattr(linkclient, "send", out)
    assert save_place(site, READER, "a.epub", "cfi:4", 0.4).status_code == 200 and len(here.linked_waiting(10)) == 1
    tick(admin, "Home", "grownup")
    assert here.linked_waiting(10) == []                                                                     # a reader who no longer sees the server sends nothing


@pytest.mark.parametrize("trouble", ["a 503", "an odd error"])
def test_a_book_the_other_server_has_trouble_with_does_not_hold_up_the_places_in_the_others(tmp_path, monkeypatch, trouble):
    receiving, site, admin, home, _ = own_pair(tmp_path, monkeypatch)
    here, there, working = receiving.state.state, home.app.state.state, linkclient.send
    for book in ("a.epub", "c.cbz?pages=2"):
        assert site.get("/linked/Home/read/books/" + book, headers=READER).status_code == 200

    def out(*args, **kwargs):
        raise linkclient.LinkError("testserver cannot be reached (ConnectionRefusedError).")

    def half(address, method, path, *args, **kwargs):
        if "a.epub" not in path:
            return working(address, method, path, *args, **kwargs)
        if trouble == "a 503":
            return 503, b""
        raise RuntimeError("nobody foresaw this")
    monkeypatch.setattr(linkedroutes, "RETRY_AFTER", 0.2)
    monkeypatch.setattr(linkclient, "send", out)
    save_place(site, READER, "a.epub", "cfi:1", 0.1)                                                        # the oldest one goes first
    save_place(site, READER, "c.cbz", "page:1", 0.5)
    monkeypatch.setattr(linkclient, "send", half)
    assert wait_until(lambda: [r["path"] for r in here.linked_waiting(10)] == ["a.epub"])
    assert there.get_progress("reader", "books", "c.cbz")["locator"] == "page:1"
    monkeypatch.setattr(linkclient, "send", working)
    assert wait_until(lambda: not here.linked_waiting(10))


def test_a_place_saved_before_the_link_was_trusted_goes_over_when_its_book_is_opened_and_only_if_it_is_newer_and_a_refusal_is_not_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(linkedroutes, "RETRY_AFTER", 3600)
    receiving, site, admin, home, calls = own_pair(tmp_path, monkeypatch, trusted_here=False)
    here, there = receiving.state.state, home.app.state.state
    for book in ("a.epub", "c.cbz?pages=2"):
        assert site.get("/linked/Home/read/books/" + book, headers=READER).status_code == 200
        assert save_place(site, READER, book.split("?")[0], "mine", 0.4).status_code == 200
    assert [c for c in calls if c[0] == "PUT"] == []                                                         # a guest link: never sent (121B)
    age(here, "linkedprogress", 100)
    there.put_progress("reader", "books", "c.cbz", "theirs", 0.8)                                            # read on Home later than here
    admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    assert here.linked_waiting(10) == [] and there.get_progress("reader", "books", "a.epub") is None         # trusted now: still nothing goes by itself
    assert place(site, READER, "a.epub").json()["locator"] == "mine" and there.get_progress("reader", "books", "a.epub")["locator"] == "mine"
    assert place(site, READER, "c.cbz").json()["locator"] == "theirs" and there.get_progress("reader", "books", "c.cbz")["locator"] == "theirs"
    assert here.linked_place("reader", "Home", "books", "c.cbz", True)["locator"] == "theirs"
    assert [c[:2] for c in calls if c[0] == "PUT"] == [("PUT", "/link/v1/progress/books/a.epub")]            # the older one here was not sent
    config = tmp_path / "sharing" / "config.toml"
    config.write_text(config.read_text(encoding="utf-8").replace('name = "reader"\n', 'name = "readerx"\n'), encoding="utf-8", newline="")
    assert save_place(site, READER, "a.epub", "later", 0.5).status_code == 200                              # no user of that name on Home any more: kept here only
    assert calls[-1][0] == "PUT" and here.linked_waiting(10) == [] and here.linked_place("reader", "Home", "books", "a.epub", True)["locator"] == "later"
    config.write_text(config.read_text(encoding="utf-8").replace('name = "readerx"\n', 'name = "reader"\n'), encoding="utf-8", newline="")
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: (_ for _ in ()).throw(linkclient.LinkError("no")))
    save_place(site, READER, "a.epub", "later still", 0.6)
    assert len(here.linked_waiting(10)) == 1
    admin.post("/users/linked/trust", content="name=Home", headers=ADMIN)                                    # trust off: what waited is a place from before the trust
    admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    assert here.linked_waiting(10) == []


# ---- step 6: importing users over a trusted link (cards 97, 101A-105A) ----------------------------------------------------------------------
def copy_pair(tmp_path, monkeypatch):
    """Home (sharing) has the users alice (an administrator, as on the other server), carol (books and comics, no uploads, may write notes, an
    administrator), dave (adult, books), erin (every library) and visitor (the shared login without a password), and the server user "own", marked as
    one of its owner's own servers. The receiving server has only alice and the library books, is linked to Home and has ticked its side.
    Returns (receiving app, its site, its admin page, Home's app, Home's admin page)."""
    (tmp_path / "sharing" / "comics").mkdir(parents=True)
    users = "".join('[[users]]\nname = "%s"\npassword_hash = "%s"\nroots = [%s]\n%s\n' % (name, hash_password("pw-" + name, n=2 ** 4), roots, more)
                    for name, roots, more in (("carol", '"books", "comics"', "upload = false\nnotes = true\nadmin = true\n"), ("dave", '"books"', "adult = true\nchild = true\n"),
                                              ("erin", '"*"', ""), ("frank", '"books"', ""), ("visitor", '"books"', "")))
    home, home_site, home_admin = server(tmp_path, "sharing", '%s[[roots]]\nname = "comics"\npath = "%s"\n\n[[server_users]]\nname = "own"\nroots = ["books"]\n'
                                         'trusted = true\n' % (users, str(tmp_path / "sharing" / "comics").replace("\\", "/")), options='anonymous_user = "visitor"')
    key = accept(home_site, invite_for(home_admin, "own")).json()["key"]
    receiving, site, admin = server(tmp_path, "receiving", '[[server_users]]\nname = "frank"\n')                    # a name that Home's frank cannot have here
    vlt = receiving.state.link_vault()
    receiving.state.state.linked_put("Home", "http://testserver:8080", vlt.seal({"key": key}, "linked", "Home"), vlt.key_id)
    link_to(monkeypatch, home_site)
    admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    return receiving, site, admin, home, home_admin


def test_the_users_of_a_trusted_link_are_copied_only_while_the_owner_has_opened_a_copy_and_an_import_adds_the_ticked_ones_with_their_password(tmp_path, monkeypatch):
    receiving, site, admin, home, home_admin = copy_pair(tmp_path, monkeypatch)
    here, there = tmp_path / "receiving" / "config.toml", tmp_path / "sharing" / "config.toml"
    own_alice = load_config(str(here)).users["alice"].password_hash

    def ask():
        return admin.post("/users/linked/import", content="name=Home", headers=ADMIN)

    def save(*chosen):
        return admin.post("/users/linked/import/save", content=urlencode([("name", "Home")] + [("user", n) for n in chosen]), headers=ADMIN)
    closed = ask()
    assert closed.status_code == 400 and "has not opened a copy of its users" in closed.text                  # nothing is handed over until the owner opens a copy
    assert save("carol").status_code == 400 and set(load_config(str(here)).users) == {"alice"}
    assert home_admin.post("/users/server/copy", content="name=own", headers=ADMIN).status_code == 303
    assert "own" in home.state.state.link_copies() and "open until" in home_admin.get("/users", headers=ADMIN).text
    shown = ask()
    assert shown.status_code == 200 and all(n in shown.text for n in ("carol", "dave", "erin")) and "scrypt$" not in shown.text
    assert "already a user here" in shown.text and "comics" in shown.text and "visitor" not in shown.text    # alice stays, the folder with no match is shown before saving
    before = here.read_bytes()
    done = save("carol", "frank", "dave", "alice", "mallory")
    assert (tmp_path / "receiving" / "config.toml.bak").read_bytes() == before                                  # one step back is before the import, not before its last user
    assert done.status_code == 200 and "carol (left out: comics)" in done.text and "Already users here, left as they were: alice" in done.text
    assert "Not imported: frank (" in done.text                                                                # one that cannot be added does not stop the others
    users = load_config(str(here)).users
    assert set(users) == {"alice", "carol", "dave"}                                                            # erin was not ticked, mallory was not offered
    carol, dave, theirs = users["carol"], users["dave"], load_config(str(there)).users
    assert (carol.roots, carol.upload, carol.notes, carol.adult, carol.admin) == (("books",), False, True, False, False)    # admin never comes along
    assert (dave.roots, dave.adult, dave.child, dave.admin) == (("books",), True, True, False) and not carol.child
    assert carol.password_hash == theirs["carol"].password_hash and users["alice"].password_hash == own_alice
    assert site.get("/", headers=basic("carol", "pw-carol")).status_code == 200                                # the same password, in force at once
    assert site.get("/", headers=basic("carol", "wrong-password")).status_code == 401
    assert "/users/linked/import" in admin.get("/users", headers=ADMIN).text
    admin.post("/users/linked/trust", content="name=Home", headers=ADMIN)
    assert "Tick Own server" in ask().text and "/users/linked/import'" not in admin.get("/users", headers=ADMIN).text
    admin.post("/users/linked/trust", content="name=Home&trusted=on", headers=ADMIN)
    home.state.state.allow_link_copy("own", now=time.time() - 700)                                             # the window ended ten minutes ago
    assert "has not opened a copy" in ask().text
    home_admin.post("/users/server/copy", content="name=own", headers=ADMIN)
    assert ask().status_code == 200
    home_admin.post("/users/server/trusted", content="name=own", headers=ADMIN)                                # an open copy on a link that is not one of its own
    assert home_admin.post("/users/server/copy", content="name=own", headers=ADMIN).status_code == 400          # and none is offered for one
    refused = ask()
    assert refused.status_code == 400 and "has not marked this link as one of its own" in refused.text
    home.state.state.revoke_link_key("own")
    assert not home.state.state.link_copy_open("own")                                                          # a new key does not inherit an open window


def test_what_a_linked_server_hands_over_is_checked_row_by_row_and_a_name_that_is_here_is_never_written_over(monkeypatch):
    good = {"name": "carol", "password_hash": hash_password("x", n=2 ** 4), "roots": ["books", "gone"], "adult": False, "upload": True, "notes": False}
    slow = "scrypt$1048576$8$1$" + "00" * 16 + "$" + "00" * 32                                                 # a hash that would make every login work for ever
    rows = [good, {**good, "name": "bad:name"}, {**good, "name": "slow", "password_hash": slow}, {**good, "name": "plain", "password_hash": "hunter2"},
            {**good, "name": "weird", "adult": "yes"}, {**good, "name": "mixed", "roots": "books"}, "nonsense", {**good, "name": "Carol2", "roots": ["*"]}]
    answer = [(200, json.dumps({"users": rows}).encode())]
    monkeypatch.setattr(linkclient, "send", lambda *a, **k: answer[0])
    got, unusable = linkimport.fetch("Home", "http://x:1", "key")
    assert [r["name"] for r in got] == ["carol", "Carol2"] and unusable == 6
    assert got[0]["child"] is False                                                                            # an older server does not send it
    planned = linkimport.plan([*got, {**good, "name": "Alice"}], {"books"}, ["alice"])
    assert [(p["name"], p["roots"], p["dropped"], p["exists"]) for p in planned] == [
        ("carol", ("books",), ("gone",), False), ("Carol2", ("*",), (), False), ("Alice", ("books",), ("gone",), True)]    # "every library" stays; letter case does not make a second user
    for body in (b"<html>", b'{"users": "all"}', b'{"people": []}'):
        answer[0] = (200, body)
        with pytest.raises(linkimport.CopyError):
            linkimport.fetch("Home", "http://x:1", "key")
