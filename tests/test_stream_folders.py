"""A folder full of station files is one flat grid of logo tiles (search, country chips, Random), and the home page has a Live card."""
from test_login_web import HTML
from test_stations import post
from test_uploads import up  # noqa: F401

from pluteus import streams


def _save(me):
    post(me, {"kind": "radio", "sub": "Norway", "stations": [{"name": "NRK P1", "url": "https://example.org/p1"},
                                                              {"name": "NRK P3", "url": "https://example.org/p3"}]})
    post(me, {"kind": "radio", "sub": "Sweden", "stations": [{"name": "Sveriges P2", "url": "https://example.org/sr2"}]})


def test_a_radio_folder_with_country_folders_is_shown_flat_with_filters(up):
    me, app, folder = up
    _save(me)
    html = me.get("/browse/uploads/Radio", headers=HTML).text
    assert "id='streams'" in html and html.count("class='pl-tile pl-stream'") == 3            # every country in one grid
    assert "data-country='Norway'" in html and "data-country='Sweden'" in html
    assert "data-country=''>All<" in html and "id='stream-search'" in html and "id='stream-random'" in html
    assert "View:" not in html                                                                  # no List / Covers switch here
    inside = me.get("/browse/uploads/Radio/Norway", headers=HTML).text
    assert inside.count("class='pl-tile pl-stream'") == 2 and "pl-stream-chips" not in inside   # no sub-folders: no chips
    plain = me.get("/browse/uploads/Radio?plain=1", headers=HTML).text
    assert "id='streams'" not in plain and "Norway" in plain                                    # the ordinary listing is one click away


def test_home_has_a_live_card_for_radio_and_iptv(up):
    me, app, folder = up
    assert "pl-live-box" not in me.get("/", headers=HTML).text                                  # nothing saved yet
    _save(me)
    home = me.get("/", headers=HTML).text
    assert "pl-live-box" in home and "pl-i-radio" in home and "Radio" in home
    assert "3 stations</span>" in home                                                          # the country folders are counted too
    post(me, {"kind": "tv", "stations": [{"name": "NRK1", "url": "https://example.org/nrk1.m3u8"}]})
    assert "1 channel</span>" in me.get("/", headers=HTML).text


def test_only_folders_made_mostly_of_station_files_count(tmp_path):
    radio_dir = tmp_path / "Radio"
    (radio_dir / "Norway").mkdir(parents=True)
    (radio_dir / "Norway" / "NRK.m3u").write_text("#EXTM3U\nhttps://example.org/a\n", encoding="utf-8")
    assert streams.is_stream_folder(str(radio_dir)) and streams.is_stream_folder(str(radio_dir / "Norway"))
    books = tmp_path / "Books"
    books.mkdir()
    for n in range(5):
        (books / ("b%d.epub" % n)).write_bytes(b"x")
    (books / "one.m3u").write_text("#EXTM3U\nhttps://example.org/a\n", encoding="utf-8")
    assert not streams.is_stream_folder(str(books))                                              # one station among books: ordinary folder
    assert not streams.is_stream_folder(str(tmp_path / "missing"))
    stations, countries, cut = streams.collect(str(radio_dir))
    assert [s["name"] for s in stations] == ["NRK"] and countries == ["Norway"] and not cut and stations[0]["kind"] == "radio"


def test_random_can_pass_over_the_stations_for_children(up):
    me, app, folder = up
    post(me, {"kind": "radio", "stations": [{"name": "Fairy FM", "url": "https://example.org/f", "audience": "kids"},
                                            {"name": "News", "url": "https://example.org/n", "audience": '"><script>'}]})
    mine = folder / "alice" / "Radio"
    assert '#EXTINF:-1 pluteus-audience="kids",Fairy FM\n' in (mine / "Fairy FM.m3u").read_text(encoding="utf-8")
    assert "#EXTINF:-1,News\n" in (mine / "News.m3u").read_text(encoding="utf-8")
    (mine / "Small").mkdir()
    (mine / "Small" / "Lullabies.m3u").write_text("#EXTM3U\nhttps://example.org/l\n", encoding="utf-8")
    (mine / "Small" / ".kids").write_text("")
    html = me.get("/browse/uploads/Radio", headers=HTML).text
    marked = {line.split("data-name='")[1].split("'")[0] for line in html.split("<li ") if " data-kids>" in line}
    assert marked == {"fairy fm", "lullabies"}
    assert not any(s["kids"] for s in streams.collect(str(mine))[0])                             # for a child there is no such mark


# ---- Edit logos: a picture sent for one station file is checked, re-made and saved beside it ----------------------------------------
def _send(me, path, body, kind="image/png"):
    from test_uploads import ORIGIN
    return me.post("/api/station-logo/uploads/" + path, content=body, headers={**ORIGIN, "content-type": kind})


def test_the_grid_has_edit_logos_only_in_the_users_own_upload_folder(up):
    me, app, folder = up
    _save(me)
    html = me.get("/browse/uploads/Radio", headers=HTML).text
    assert "id='stream-edit'" in html and html.count("class='pl-logo-edit'") == 3 and "id='stream-file'" in html


def test_a_logo_is_saved_beside_the_station_file_and_replaced_by_the_next(up):
    from test_logos import png_bytes
    me, app, folder = up
    _save(me)
    mine = folder / "alice" / "Radio" / "Norway"
    r = _send(me, "Radio/Norway/NRK P1.m3u", png_bytes((64, 64)))
    assert r.status_code == 200 and "/cover/uploads/Radio/Norway/NRK%20P1.m3u" in r.json()["url"]
    assert (mine / "NRK P1.png").is_file()
    from PIL import Image
    import io
    jpeg = io.BytesIO()
    Image.new("RGB", (600, 300), (200, 30, 30)).save(jpeg, "JPEG")
    assert _send(me, "Radio/Norway/NRK P1.m3u", jpeg.getvalue(), "image/jpeg").status_code == 200
    assert (mine / "NRK P1.jpg").is_file() and not (mine / "NRK P1.png").exists()               # the old picture is replaced, not kept beside
    with Image.open(mine / "NRK P1.jpg") as saved:
        assert max(saved.size) == 512                                                          # made no larger than the limit
    grid = me.get("/browse/uploads/Radio", headers=HTML).text
    assert "NRK%20P1.m3u" in grid and "pl-logo-img" in grid


def test_a_logo_that_is_not_a_picture_or_not_for_a_station_file_is_refused(up):
    from test_logos import png_bytes
    me, app, folder = up
    _save(me)
    assert _send(me, "Radio/Norway/NRK P1.m3u", b"<html>not a picture</html>").status_code == 400
    assert _send(me, "Radio/Norway/Missing.m3u", png_bytes((64, 64))).status_code == 404       # no such station file
    assert _send(me, "Radio/Norway/NRK P1.png", png_bytes((64, 64))).status_code == 404        # not a station file
    for sneaky in ("Radio/../../x.m3u", "Radio/%2e%2e/%2e%2e/x.m3u", "Radio/..%2f..%2fx.m3u"):
        assert _send(me, sneaky, png_bytes((64, 64))).status_code in (307, 400, 404)           # never reaches outside the station folders
    assert not (folder / "x.png").exists() and not (folder / "alice" / "x.png").exists()
    assert not list((folder / "alice" / "Radio" / "Norway").glob("*.png"))
    assert me.post("/api/station-logo/uploads/Radio/Norway/NRK P1.m3u", content=png_bytes((64, 64))).status_code in (403, 400)   # no Origin: refused
