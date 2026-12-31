"""What Random mix, Shuffle and the random calls of music apps may hold (mix.py)."""
import wave

import pytest
from conftest import basic
from starlette.testclient import TestClient

from pluteus import mix
from pluteus.app import create_app
from pluteus.auth import hash_password
from pluteus.config import parse_config
from pluteus.fs import Library

ORIGIN = {"Origin": "http://testserver"}


def sound(path, seconds):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(1), w.setframerate(1000)
        w.writeframes(b"\x80" * (1000 * seconds))


@pytest.fixture
def site(tmp_path):
    music = tmp_path / "music"
    for name in ("Band/One/song a", "Band/One/song b", "Band/song c", "Kids/Zoo/fox", "Late/Club/night", "Rain/Long/rain"):
        sound(music / (name + ".wav"), 60)
    sound(music / "Band" / "One" / "click.wav", 5)
    (music / "Band" / "One" / "clip.mp4").write_bytes(b"\0" * 50)
    (music / "Band" / "One" / "odd.mp3").write_bytes(b"\0" * 50)                 # its length cannot be read
    (music / "Books" / "Tale").mkdir(parents=True)
    (music / "Books" / "Tale" / "tale.m4b").write_bytes(b"\0" * 50)
    for marker in ("Kids/.kids", "Late/.adult", "Rain/.noshuffle"):
        (music / marker).write_text("")
    for n in range(40):
        (tmp_path / "books" / str(n)).mkdir(parents=True)

    def user(name, **more):
        return {"name": name, "password_hash": hash_password("pw-" + name, n=2 ** 4), "roots": ["*"], **more}
    cfg = parse_config({"server": {"subsonic": True}, "roots": [{"name": "music", "path": str(music)}, {"name": "books", "path": str(tmp_path / "books")}],
                        "users": [user("grown", adult=True), user("plain"), user("child", child=True, adult=True)]})
    client = TestClient(create_app(cfg))
    client.music = music
    return client


def titles(site, who, url):
    return sorted(i["title"] for i in site.get(url, headers=basic(who, "pw-" + who)).json()["items"])


BAND = ["odd", "song a", "song b", "song c"]


@pytest.mark.parametrize("who, more", [("plain", []), ("grown", ["night"]), ("child", ["fox"])])
def test_the_same_rules_hold_in_random_mix_shuffle_and_music_apps(site, who, more):
    """No kids folder for a grown-up, no adult folder for a child (who has the adult right here), nothing short, marked or an audiobook."""
    expected = sorted(BAND + more)
    assert titles(site, who, "/api/mix") == expected and titles(site, who, "/api/queue/music?mix=1") == sorted(expected + ["clip"])
    site.app.state.state.set_appkey(who, "key-" + who * 5)

    def rest(call, **params):
        return site.get("/rest/" + call, params={"u": who, "p": "key-" + who * 5, "f": "json", **params}).json()["subsonic-response"]
    songs = rest("getRandomSongs", size="50")["randomSongs"]["song"]
    assert sorted(s["title"] for s in songs) == expected and all(s["size"] for s in songs)
    albums = set()
    for _ in range(40):
        albums |= {a["name"] for a in rest("getAlbumList2", type="random", size="20")["albumList2"]["album"]}
    assert albums == {"Band", "One"} | ({"Club"} if who == "grown" else {"Zoo"} if who == "child" else set())


def test_a_marker_changes_nothing_by_hand(site):
    assert titles(site, "plain", "/api/queue/music") == sorted(BAND + ["click", "fox", "rain", "tale"])         # Play all
    assert titles(site, "plain", "/api/queue/music/Kids?mix=1") == ["fox"]                                       # Shuffle pressed in the folder itself
    assert "Kids" in site.get("/browse/music", headers=basic("plain", "pw-plain")).text


def test_a_mix_with_videos(site):
    assert titles(site, "plain", "/api/mix?kind=both") == sorted(BAND + ["clip"])
    items = site.get("/api/mix?kind=video", headers=basic("plain", "pw-plain")).json()["items"]
    assert [(i["title"], i["page"], i["video"]) for i in items] == [("clip", "/view/music/Band/One/clip.mp4", True)]


def test_a_folder_with_only_videos_can_be_shuffled(site):
    (site.music / "Clips").mkdir()
    (site.music / "Clips" / "film.mp4").write_bytes(b"\0" * 50)
    listed = site.get("/api/queue/music/Clips", headers=basic("plain", "pw-plain")).json()
    assert listed["items"] == [] and listed["videos"] is True                                                    # Play all plays songs
    assert titles(site, "plain", "/api/queue/music/Clips?mix=1") == ["film"]
    assert site.get("/api/queue/music/Kids", headers=basic("plain", "pw-plain")).json()["videos"] is False


def test_the_shortest_song_is_a_choice_in_settings(site):
    def choose(value):
        site.post("/settings", data={"mix_shortest": value}, headers={**ORIGIN, **basic("plain", "pw-plain")})
    assert "name='mix_shortest' min='0' max='600' value='45'" in site.get("/settings", headers=basic("plain", "pw-plain")).text
    choose("0")
    assert titles(site, "plain", "/api/mix") == sorted(BAND + ["click"])
    choose("61")
    assert titles(site, "plain", "/api/mix") == ["odd"] and titles(site, "plain", "/api/queue/music?mix=1") == ["clip", "odd"]
    choose("-5")
    assert titles(site, "plain", "/api/mix") == ["odd"]                                                          # junk changes nothing


def test_a_pick_from_a_big_library_opens_few_folders_and_repeats_nothing(tmp_path):
    for artist in range(30):
        for album in range(5):
            folder = tmp_path / "music" / ("Artist %d" % artist) / ("Album %d" % album)
            folder.mkdir(parents=True)
            for n in range(10):
                (folder / ("%02d.mp3" % n)).write_bytes(b"")
    cfg = parse_config({"roots": [{"name": "music", "path": str(tmp_path / "music")}], "users": [{"name": "a", "password_hash": hash_password("x", n=2 ** 4), "roots": ["*"]}]})
    lib, opened = Library(cfg), []
    real = lib.list_dir
    lib.list_dir = lambda *a, **k: opened.append(a[2]) or real(*a, **k)
    found = mix.pick(lib, None, cfg.users["a"], ["music"], 50, 0)
    assert len(found) == 50 == len({e.parts for _, e in found}) and len({e.parts[0] for _, e in found}) > 8
    assert len(opened) <= 60 and len(opened) == len(set(opened))
