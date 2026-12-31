"""Playlists: the web pages and their API, .m3u files dropped in a folder, the copies in the upload folder, and the Subsonic calls."""
import json
import os
import shutil

import pytest
from conftest import basic
from starlette.testclient import TestClient

from pluteus import playlists
from pluteus.app import create_app
from pluteus.auth import hash_password
from pluteus.config import parse_config
from pluteus.subsonic import make_id

SAME = {"Origin": "http://testserver", "Content-Type": "application/json"}
KEY = "key-of-alice-0123456789"
A, B, C = "/raw/music/Band/One/01%20A.mp3", "/raw/music/Band/One/02%20B.mp3", "/raw/music/Band/Two/03%20C.mp3"


@pytest.fixture
def site(tmp_path):
    music = tmp_path / "music"
    for rel in ("Band/One/01 A.mp3", "Band/One/02 B.mp3", "Band/Two/03 C.mp3", "Band/Two/clip.mp4", "Late/night.mp3"):
        path = music / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\0" * 64)
    (music / "Late" / ".adult").write_text("")
    talks = tmp_path / "talks"
    talks.mkdir()
    (talks / "talk.mp3").write_bytes(b"\0" * 64)

    def user(name, **more):
        return {"name": name, "password_hash": hash_password("pw-" + name, n=2 ** 4), "roots": ["*"], "upload": True, **more}
    cfg = parse_config({"server": {"subsonic": True, "uploads_dir": str(tmp_path / "up"), "data_dir": str(tmp_path / "data")},
                        "roots": [{"name": "music", "path": str(music)}, {"name": "talks", "path": str(talks), "subsonic": False}],
                        "users": [user("alice"), user("bob")]})
    client = TestClient(create_app(cfg))
    client.app.state.state.set_appkey("alice", KEY)
    client.music, client.up = music, tmp_path / "up" / "alice"
    return client


def send(site, path, data, who="alice", method="POST"):
    return site.request(method, "/api/playlists" + path, content=json.dumps(data), headers={**SAME, **basic(who, "pw-" + who)})


def page(site, path, who="alice"):
    return site.get(path, headers=basic(who, "pw-" + who))


def stored(site, ident=1, who="alice"):
    return ["/".join((root, *parts)) for root, parts in site.app.state.state.playlist(who, ident)["items"]]


def rest(site, call, **params):
    r = site.get("/rest/" + call, params={"u": "alice", "p": KEY, "f": "json", "c": "test", **params})
    return r.json()["subsonic-response"]


def song(path, root="music"):
    return make_id(root, path.split("/"))


# ---- the web pages -------------------------------------------------------------------------------------------------------------------
def test_a_queue_is_saved_changed_and_deleted(site):
    made = send(site, "", {"name": "  Road\ttrip ", "items": [A, B, C]}).json()
    assert made == {"id": 1, "name": "Road trip", "count": 3, "url": "/playlists/1"}
    html = page(site, "/playlists/1").text
    assert html.index("01 A") < html.index("02 B") < html.index("03 C") and "data-url='%s'" % A in html
    assert "Road trip" in page(site, "/").text and "Road trip" in page(site, "/playlists").text
    assert send(site, "/1", {"op": "move", "index": 2, "to": 0, "url": C}).status_code == 200
    assert send(site, "/1", {"op": "remove", "index": 1, "url": A}).status_code == 200
    assert stored(site) == ["music/Band/Two/03 C.mp3", "music/Band/One/02 B.mp3"]
    assert send(site, "/1", {"op": "add", "items": [A]}).json()["count"] == 3
    assert send(site, "/1", {"op": "rename", "name": "Home"}).json()["name"] == "Home"
    assert send(site, "/1", {}, method="DELETE").status_code == 200
    assert page(site, "/playlists/1").status_code == 404 and send(site, "/1", {"op": "rename", "name": "x"}).status_code == 404


def test_a_page_that_is_out_of_date_changes_nothing(site):
    """The list was changed in another tab or an app: the song at that place is another one now."""
    send(site, "", {"name": "x", "items": [A, B, C]})
    for change in ({"op": "remove", "index": 0, "url": B}, {"op": "remove", "index": 9, "url": B}, {"op": "move", "index": 0, "to": 3, "url": A},
                   {"op": "remove", "index": True, "url": B}):
        assert send(site, "/1", change).status_code == 409
    assert len(stored(site)) == 3


def test_a_playlist_is_private_and_opens_nothing_that_is_closed(site):
    send(site, "", {"name": "mine", "items": [A, B]})
    assert page(site, "/playlists/1", "bob").status_code == 404 and send(site, "/1", {"op": "rename", "name": "x"}, "bob").status_code == 404
    assert send(site, "/1", {}, "bob", "DELETE").status_code == 404 and "mine" not in page(site, "/playlists", "bob").text
    refused = send(site, "", {"name": "adult", "items": ["/raw/music/Late/night.mp3", "/raw/music/../secret.mp3", "/raw/nowhere/x.mp3"]})
    assert refused.status_code == 409 and refused.json()["error"] == "There is nothing to save."
    (site.music / "Band" / "One" / ".adult").write_text("")                 # closed after it was saved
    site.app.state.library._markers.clear()
    html = page(site, "/playlists/1").text
    assert "01 A" not in html and "2 songs of this list cannot be opened now" in html
    assert send(site, "", {"name": "x", "items": [A]}, "alice").status_code == 409
    assert site.post("/api/playlists", content="{}", headers=basic("alice", "pw-alice")).status_code == 403          # from another site


def test_songs_that_are_gone_are_taken_off_but_not_those_on_a_drive_that_is_away(site, tmp_path):
    send(site, "", {"name": "x", "items": [A, B, "/raw/talks/talk.mp3"]})
    os.remove(site.music / "Band" / "One" / "01 A.mp3")
    shutil.rmtree(tmp_path / "talks")
    assert send(site, "/1", {"op": "tidy"}).status_code == 200
    assert stored(site) == ["music/Band/One/02 B.mp3", "talks/talk.mp3"]


def test_a_user_that_is_removed_leaves_no_playlists(site):
    send(site, "", {"name": "x", "items": [A]})
    site.app.state.state.purge_user("alice")
    assert site.app.state.state.playlists("alice") == []


# ---- .m3u files --------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("address, found", [
    ("../One/01 A.mp3", ("music", ("Band", "One", "01 A.mp3"))), (".\\sub\\x.mp3", ("music", ("Band", "Two", "sub", "x.mp3"))),
    ("../../../talks/talk.mp3", ("talks", ("talk.mp3",))), ("../../../../x.mp3", None), ("../../../talks", None)])
def test_where_a_relative_address_leads(address, found):
    assert playlists.resolve(("music", "Band", "Two"), address) == found


def test_a_dropped_m3u_with_relative_paths_opens_as_a_playlist(site):
    (site.music / "Band" / "Two" / "mix.m3u").write_text(
        "#EXTM3U\n#EXTINF:12,First, one\n../One/01 A.mp3\n03 C.mp3\nclip.mp4\nC:\\Windows\\media\\ding.mp3\n../../Late/night.mp3\ngone.mp3\n", encoding="utf-8")
    html = page(site, "/view/music/Band/Two/mix.m3u").text
    assert html.index("First, one") < html.index("03 C") < html.index("clip") and "3 songs of this list cannot be opened now" in html
    assert "night" not in html and "Rename" not in html and "ding" not in html
    assert "ding.mp3" in page(site, "/view/music/Band/Two/mix.m3u?as=text").text


def test_a_folder_of_playlists_is_no_station_folder_and_one_among_stations_is_not_lost(site):
    folder = site.music / "Lists"
    folder.mkdir()
    (folder / "mix.m3u").write_text("../Band/One/01 A.mp3\n")
    assert "id='streams'" not in page(site, "/browse/music/Lists").text
    (folder / "Radio.m3u").write_text("https://example.org/live.mp3\n")
    html = page(site, "/browse/music/Lists").text
    assert "id='streams'" in html and "Show 1 other file too" in html and "/view/music/Lists/mix.m3u" not in html


# ---- the copies in the upload folder ----------------------------------------------------------------------------------------------------
def copies(site):
    folder = site.up / "Playlists"
    return {f.name: f.read_text(encoding="utf-8") for f in folder.iterdir()} if folder.is_dir() else {}


def test_the_copies_follow_the_playlists_and_leave_other_files_alone(site):
    site.up.mkdir(parents=True)
    (site.up / "own.mp3").write_bytes(b"\0" * 64)
    send(site, "", {"name": "Mix", "items": [A, "/raw/uploads/own.mp3"]})
    assert copies(site) == {}                                                 # off until the user asks for them
    assert "name='playlist_files'" in page(site, "/settings").text
    (site.up / "Playlists").mkdir()
    (site.up / "Playlists" / "Mix.m3u").write_text("song.mp3\n")            # made by hand: never replaced
    site.post("/settings", data={"playlist_files": "yes"}, headers={"Origin": "http://testserver", **basic("alice", "pw-alice")})
    made = copies(site)
    assert set(made) == {"Mix.m3u", "Mix (2).m3u"} and made["Mix.m3u"] == "song.mp3\n"
    assert "\n../../music/Band/One/01 A.mp3\n" in made["Mix (2).m3u"] and "\n../own.mp3\n" in made["Mix (2).m3u"]
    html = page(site, "/view/uploads/Playlists/Mix%20(2).m3u").text       # the copy opens as the same list
    assert "data-url='%s'" % A in html and "data-url='/raw/uploads/own.mp3'" in html
    send(site, "/1", {"op": "rename", "name": "Mix: new"})
    assert set(copies(site)) == {"Mix.m3u", "Mix_ new.m3u"}
    rest(site, "deletePlaylist", id="1")
    assert set(copies(site)) == {"Mix.m3u"}


# ---- Subsonic ------------------------------------------------------------------------------------------------------------------------------
def test_an_app_makes_reads_changes_and_deletes_a_playlist(site):
    made = rest(site, "createPlaylist", name="App", songId=[song("Band/One/01 A.mp3"), song("Band/Two/03 C.mp3")])["playlist"]
    assert made["name"] == "App" and made["songCount"] == 2 and [s["title"] for s in made["entry"]] == ["01 A", "03 C"]
    ident = made["id"]
    assert rest(site, "updatePlaylist", playlistId=ident, name="Two", comment="hi", songIdToAdd=song("Band/One/02 B.mp3"), songIndexToRemove="0")["status"] == "ok"
    listed = rest(site, "getPlaylists")["playlists"]["playlist"]
    assert [(p["id"], p["name"], p["comment"], p["songCount"], p["owner"], p["public"]) for p in listed] == [(ident, "Two", "hi", 2, "alice", False)]
    assert [s["title"] for s in rest(site, "getPlaylist", id=ident)["playlist"]["entry"]] == ["03 C", "02 B"]
    replaced = rest(site, "createPlaylist", playlistId=ident, songId=song("Band/One/01 A.mp3"))["playlist"]
    assert replaced["name"] == "Two" and [s["title"] for s in replaced["entry"]] == ["01 A"]
    assert "Two" in page(site, "/playlists").text
    assert rest(site, "deletePlaylist", id=ident)["status"] == "ok" and rest(site, "getPlaylists")["playlists"] == {"playlist": []}


def test_what_an_app_may_not_see_stays_in_the_list_and_does_not_shift_its_numbers(site):
    send(site, "", {"name": "mixed", "items": ["/raw/talks/talk.mp3", A, "/raw/music/Band/Two/clip.mp4", B]})
    assert [s["title"] for s in rest(site, "getPlaylist", id="1")["playlist"]["entry"]] == ["01 A", "02 B"]
    rest(site, "updatePlaylist", playlistId="1", songIndexToRemove="1")
    assert stored(site) == ["talks/talk.mp3", "music/Band/One/01 A.mp3", "music/Band/Two/clip.mp4"]
    rest(site, "createPlaylist", playlistId="1", songId=song("Band/Two/03 C.mp3"))
    assert stored(site) == ["music/Band/Two/03 C.mp3", "talks/talk.mp3", "music/Band/Two/clip.mp4"]


def test_what_the_subsonic_calls_refuse(site):
    send(site, "", {"name": "bobs", "items": [A]}, "bob")
    codes = [rest(site, call, **params)["error"]["code"] for call, params in (
        ("getPlaylist", {"id": "1"}), ("deletePlaylist", {"id": "1"}), ("updatePlaylist", {"playlistId": "1", "name": "x"}),
        ("createPlaylist", {"playlistId": "1", "songId": song("Band/One/01 A.mp3")}), ("getPlaylist", {"id": "x"}), ("getPlaylist", {}),
        ("createPlaylist", {}), ("getPlaylists", {"username": "bob"}))]
    assert codes == [70, 70, 70, 70, 70, 10, 10, 50] and stored(site, 1, "bob") == ["music/Band/One/01 A.mp3"]
    kept = rest(site, "createPlaylist", name="n", songId=[song("Late/night.mp3"), song("talk.mp3", "talks"), "junk", song("Band/One/01 A.mp3")])["playlist"]
    assert [s["title"] for s in kept["entry"]] == ["01 A"]


def test_a_long_playlist_sent_as_a_form(site):
    songs = [song("Band/One/01 A.mp3")] * 1500
    r = site.post("/rest/createPlaylist", data={"u": "alice", "p": KEY, "f": "json", "name": "long", "songId": songs})
    assert r.json()["subsonic-response"]["playlist"]["songCount"] == 1500
    site.post("/rest/savePlayQueue", data={"u": "alice", "p": KEY, "id": songs[:300], "current": songs[0]})     # apps send the queue the same way
    assert len(rest(site, "getPlayQueue")["playQueue"]["entry"]) == 300
