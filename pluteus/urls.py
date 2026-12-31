"""Builds the server's own URLs (percent-encoded, honouring a reverse-proxy base path)."""
from __future__ import annotations

from urllib.parse import quote, urlencode


class Urls:
    def __init__(self, base_path: str = ""):
        self.base = base_path

    def _build(self, kind: str, root: str | None = None, parts=()) -> str:
        segs = [kind]
        if root:
            segs.append(root)
        segs.extend(parts)
        return self.base + "/" + "/".join(quote(s, safe="") for s in segs)

    def home(self) -> str:
        return self.base + "/"

    def browse(self, root: str | None = None, parts=()) -> str:
        return self._build("browse", root, parts)

    def opds(self, root: str | None = None, parts=()) -> str:
        return self._build("opds", root, parts)

    def download(self, root: str, parts) -> str:
        return self._build("dl", root, parts)

    def read(self, root: str, parts) -> str:
        return self._build("read", root, parts)

    def view(self, root: str, parts) -> str:
        return self._build("view", root, parts)

    def raw(self, root: str, parts) -> str:
        return self._build("raw", root, parts)

    def ereader(self, root: str | None = None, parts=()) -> str:
        return self._build("ereader", root, parts)

    def opds_shelf(self, shelf: str) -> str:
        return self.base + "/opds-shelves/" + shelf

    def shelf(self, shelf: str, root: str, parts) -> str:
        return self.base + "/api/shelf/" + shelf + "/" + "/".join(quote(s, safe="") for s in (root, *parts))

    def thumb(self, root: str, parts) -> str:
        return self._build("thumb", root, parts)

    def cover(self, root: str, parts) -> str:
        return self._build("cover", root, parts)

    def relay(self, root: str, parts, index: int) -> str:
        """Station number `index` of a station file, played through the server (the relay)."""
        return "%s?i=%d" % (self._build("relay", root, parts), index)

    def cast_media(self, token: str, name: str) -> str:
        """A file for a Chromecast: the token (made by cast.sign) says which file and for whom; the name only helps the receiver."""
        return "%s/cast/%s/%s" % (self.base, token, quote(name, safe=""))

    def my_streams(self) -> str:
        return self.base + "/settings/streams"

    def relay_piece(self, token: str) -> str:
        """One piece (playlist, segment, key) of a relayed HLS stream, named by a token only the server can make."""
        return "%s/relay-piece/%s" % (self.base, token)

    def stations(self, kind: str) -> str:
        """The page that finds radio stations (kind radio) or TV channels (kind tv) and saves them into the upload folder."""
        return "%s/stations/%s" % (self.base, kind)

    def stations_save(self) -> str:
        return self.base + "/api/stations"

    def shell(self) -> str:
        """The outer page that keeps the player going while the site is shown in a frame."""
        return self.base + "/shell"

    def subs(self, root: str, parts, index: int) -> str:
        """Subtitle number `index` of a video, as WebVTT."""
        return "%s?i=%d" % (self._build("subs", root, parts), index)

    def api(self, kind: str, root: str, parts) -> str:
        return self.base + "/api/" + kind + "/" + "/".join(quote(s, safe="") for s in (root, *parts))

    def cbz(self, root: str, parts, tail: str = "") -> str:
        url = self.base + "/cbz/" + "/".join(quote(s, safe="") for s in (root, *parts))
        return url + ("/" + tail if tail else "")

    def zip_entry(self, root: str, parts, index: int, mode: str) -> str:
        """An entry inside a zip file: mode is dl (download), raw (an image, inline) or text (the text viewer)."""
        return "%s/zip/%s?i=%d&as=%s" % (self.base, "/".join(quote(s, safe="") for s in (root, *parts)), index, mode)

    def static(self, path: str) -> str:
        return self.base + "/static/" + path

    def theme(self, name: str, path: str) -> str:
        return "%s/theme/%s/%s" % (self.base, quote(name, safe=""), path)

    def login(self, next_url: str = "") -> str:
        return self.base + "/login" + ("?" + urlencode({"next": next_url}) if next_url else "")

    def logout(self) -> str:
        return self.base + "/logout"

    def note(self, root: str, parts=(), name: str = "") -> str:
        """The editor for a folder's note (name: which note file; empty to start a new one)."""
        return self._build("note", root, parts) + ("?" + urlencode({"name": name}) if name else "")

    def upload(self, root: str, parts=()) -> str:
        return self._build("upload", root, parts)

    def files(self, op: str, root: str, parts=()) -> str:
        """POST target for file operations in the upload folder: op is rename, delete or mkdir."""
        return self.base + "/files/" + op + "/" + "/".join(quote(s, safe="") for s in (root, *parts))

    def dismiss(self, root: str, parts) -> str:
        """POST target that takes a file off the home page list."""
        return self.base + "/dismiss/" + "/".join(quote(s, safe="") for s in (root, *parts))

    def share(self) -> str:
        return self.base + "/share"

    def manifest(self) -> str:
        return self.base + "/manifest.webmanifest"

    def playlists(self, ident: int | None = None) -> str:
        """The page of all playlists, or of one."""
        return self.base + "/playlists" + ("" if ident is None else "/%d" % ident)

    def playlists_api(self, ident: int | None = None) -> str:
        return self.base + "/api/playlists" + ("" if ident is None else "/%d" % ident)

    def mix(self) -> str:
        return self.base + "/api/mix"

    def settings(self) -> str:
        return self.base + "/settings"

    def linked(self, server: str) -> str:
        """The page of a linked server (another Pluteus whose folders this one shows): its libraries."""
        return "%s/linked/%s" % (self.base, quote(server, safe=""))


class LinkedUrls(Urls):
    """The addresses of one linked server's folders on this site (/linked/<server>/...), so the ordinary folder page and readers can be drawn
    for them. `pages` holds the page count of the comics on the page being drawn: the other server tells it only in a listing, so the reader
    link carries it."""

    def __init__(self, base_path: str, server: str, pages: dict | None = None):
        super().__init__(base_path)
        self.server = server
        self.pages = pages or {}

    def _build(self, kind: str, root: str | None = None, parts=()) -> str:
        return self.linked(self.server) + super()._build(kind, root, parts)[len(self.base):]

    def read(self, root: str, parts) -> str:
        count = self.pages.get(tuple(parts))
        return self._build("read", root, parts) + ("?pages=%d" % count if count else "")

    def view(self, root: str, parts) -> str:
        return self.download(root, parts)               # only an EPUB or a comic opens; any other file downloads

    def cbz(self, root: str, parts, tail: str = "") -> str:
        return self._build("cbz", root, parts) + ("/" + tail if tail else "")

    def api(self, kind: str, root: str, parts) -> str:
        return "%s/api/%s" % (self.linked(self.server), "/".join(quote(s, safe="") for s in (kind, root, *parts)))

    def dismiss(self, root: str, parts) -> str:
        return self._build("dismiss", root, parts)


def with_page(href: str, page: int) -> str:
    return href if page <= 1 else "%s?page=%d" % (href, page)
