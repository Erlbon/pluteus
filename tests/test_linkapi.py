"""The /link/v1 API: another pluteus server's key opens it and nothing else, and what it gets is only what that server user was given."""
import pytest
from cbz_factory import make_cbz, png
from conftest import basic
from epub_factory import make_epub
from starlette.testclient import TestClient

from pluteus.app import create_app
from pluteus.auth import hash_password
from pluteus.config import ConfigError, load_config, parse_config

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
