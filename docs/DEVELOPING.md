# Developing Pluteus

This page is for people who change or build the program. The user pages are listed in the [README](../README.md).

**Status:** released since 2026-10-13, feature complete and in daily use. It is being tested on real devices before 1.0. The plans are in the [roadmap](ROADMAP.md).

Pluteus is a small, filesystem-first server in Python: no Java, low memory, no scanning step. It was built as a light replacement for Ubooquity, for people who keep their library as
plain folders on disk. It has been tested on about 10 TB of books and comics.

## Contents

- [Design rules](#design-rules)
- [Run from source](#run-from-source)
- [Tests](#tests)
- [Builds and releases](#builds-and-releases)
- [Addresses](#addresses)
- [How the parts work](#how-the-parts-work)
- [Speed](#speed)
- [Windows notes](#windows-notes)
- [Icon and themes](#icon-and-themes)
- [Not done yet](#not-done-yet)

How each part is protected is in [security-design.md](security-design.md).

## Design rules

- **Filesystem first.** Folders are read live from disk. There is no library-wide index, so nothing to rescan or corrupt. No feature that needs one is planned: global search, "recently
  added", duplicate detection. Folder listings can be sorted by name, type, size or modified date: that reorders the one folder being shown.
- **Light.** No new daemons or heavy dependencies. State is a few small SQLite files.
- **Skinnable.** Every page and both readers are styled by CSS variables and replaceable theme files, which reload without a restart.
- **Behind a proxy.** `base_path` works whether the proxy strips the prefix or not. `trust_proxy`, `allowed_hosts` and `cookie_secure` cover HTTPS termination in front of it.

### Why filesystem-first

Library servers that index everything into a database flatten the folder tree and need long rescans on a multi-terabyte library. Pluteus does the opposite:

- The **folder tree is the catalogue**. Every folder is one OPDS feed and one web page, read live with `os.scandir()` when you open it. It works the moment it starts and never needs a
  rescan.
- Numbering such as `3.23 - Vertigo` sorts naturally (3.9 before 3.10) and is hidden in display names.
- The only cache is a disposable SQLite one, for example for the title, author and series read from the EPUBs on the page you are looking at. It is never a source of truth and can be deleted
  at any time.

### What it does not do, on purpose

- No library database, no search across the whole library (only a name match for Subsonic apps), no "recently added" and no duplicate detection.
- No online metadata look-ups: it only reads the tags already inside your files.
- No HEIC conversion, no transcoding, no docked mini-player, and no accounts for sign-up.

Cover thumbnails exist but are off by default. They are made from the files when someone asks, never in the background. Anything that would need scanning the tree is left out on purpose:
that lightness is the point. It is not a replacement for Nextcloud, Calibre or Jellyfin.

## Run from source

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
copy config.example.toml config.toml
.\.venv\Scripts\python -m pluteus hash-password          # paste the output into config.toml
.\.venv\Scripts\python -m pluteus check-config --config config.toml
.\.venv\Scripts\python -m pluteus serve --config config.toml
```

Then open `http://localhost:8080/` in a browser, or add `http://<host>:8080/opds` as a catalogue in an OPDS reader. Reader apps log in with HTTP Basic. Browsers get a login page and a
session cookie. Without `--config` and a command, `python -m pluteus` does the same as the downloaded program: it uses the settings folder, or `PLUTEUS_HOME` if that is set.

`pip install` also puts `pluteus` and `pluteus-admin` (the admin window) beside Python.

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

The tests (more than 1400) build a fake library in pytest's `tmp_path`. They cover:

- login and sessions, throttling, per-user roots, the adult marker, exclusions;
- natural order and paging, sorting, display names;
- path traversal (including Windows short names), Range downloads, and a folder whose name ends in a dot;
- the readers, the viewers, and the app interfaces.

The tests that drive a real browser (`tests/*_browser.py`: the readers, the player) skip themselves unless Playwright and Google Chrome are there. Install them with
`.\.venv\Scripts\python -m pip install -e ".[dev,browser]"`. On GitHub a separate job runs them and fails if one is skipped. The full test suite runs before every push.

## Builds and releases

**A release.** Change the version in `pluteus/__init__.py` and `pyproject.toml`, and give `pluteus/CHANGELOG.md` a section for it, such as `## 0.5.0 - 2026-01-31`. When this
reaches `main`, `.github/workflows/tag.yml` makes the tag `v0.5.0` and starts the release workflow. You can also push the tag yourself. The release workflow
builds and tests the Windows and Linux programs, and publishes them only when both builds and the whole Tests workflow (Windows, Linux and the browser tests) pass. The comments in `.github/workflows/release.yml` tell more.

**Pinned builds.** The downloads and the Docker image are built from exact files:

- The Python packages come from `requirements.lock` (the image) and `requirements-build.lock` (the release jobs: the same versions plus pytest and PyInstaller). They are installed with
  `pip --require-hashes`.
- The Docker base images are pinned by digest, and the GitHub actions by commit.

To move to newer packages: `py -3.12 tools/make_lock.py --work <an empty scratch folder>`, run the tests, commit both files. The comments in `Dockerfile`, `tools/linux-build/Dockerfile`
and `.github/workflows/` say how to move the other pins.

**Security fixes in the image.** A rebuild gives the same image every time, so it does not pick up Python and Debian security fixes on its own. `--pull` has nothing newer to fetch for a
digest. The fixes arrive with a new Pluteus version that moves the digest. To take them earlier, put the current digest in the `Dockerfile` yourself and rebuild:
`docker buildx imagetools inspect python:3.12-slim` prints it. Do one or the other at least monthly.

**The changelog** ships inside the package (`pluteus/CHANGELOG.md`), so the About page works offline and in Docker. The release workflow reads the section of the version.

**Security advisories.** The update check of the admin page (`update_check`, `update_repo`) reads the published advisories. To raise the red flag, publish a GitHub security advisory
(repository, Security, Advisories) with the affected range, for example `< 0.3.2`, and the patched version.

**The README** goes into the installer and the Linux archive. Only `LICENSE` lies beside it in both, so every other link in it is a full GitHub address.

## Addresses

| URL | What |
|---|---|
| `/` | web: list of your roots |
| `/browse/{root}/{path}` | web: folder listing, paged |
| `/view/{root}/{path}` | web: the viewer for a file, chosen by its type |
| `/opds`, `/opds/{root}/{path}` | OPDS 1.2 navigation / acquisition feeds, paged (`?page=N`) |
| `/opds-shelves/favourite`, `/opds-shelves/next` | OPDS feeds of a user's favourites and read-next lists |
| `/k/<app key>/opds` | the OPDS feeds without a login, for apps that send none |
| `/dl/{root}/{path}` | download, with `Range` support |
| `/raw/{root}/{path}` | images, audio, video and PDF, shown inline |
| `/cbz/{root}/{path}?page=N` | one page of a comic (from 0) |
| `/zip/{root}/{path}?i=N&as=dl\|raw\|text` | one entry of a zip file |
| `/rest/{name}` | Subsonic / OpenSubsonic API (`subsonic = true`) |
| `/dav/{root}/{path}` | read-only WebDAV (`webdav = true`) |
| `/kosync/...` | KOReader progress sync (`kosync = true`) |
| `/kobo/<app key>/...` | Kobo sync for a Kobo's own reader (`kobo = true`) |
| `/link/v1/...` | what a linked server may ask |
| `/linked/{server}/...` | a linked server's folders, readers, downloads and covers, drawn through its `/link/v1`, and the place in its books, kept here (`linkedroutes.py`) |
| `/ereader`, `/e` | the library as plain pages for an e-reader's web browser |
| `/thumb/{root}/{path}?w=N` | cover thumbnail (`thumbnails = true`) |
| `/cover/{root}/{path}` | the picture of a song or a folder (player, folder page) |
| `/playlists`, `/playlists/{id}` | the user's playlists |
| `/api/mix` | JSON: a random mix from the user's libraries (`kind=both` or `kind=video`; without it only songs) |
| `/api/playlists`, `/api/playlists/{id}` | JSON: list, make, change (`op`: add, move, remove, rename, tidy) and delete a playlist |
| `/api/shelf/...`, `/api/bookmarks/...`, `/api/progress/...` | per-user JSON for the pages |
| `POST /upload/uploads[/{folder}]` | multipart upload into a folder of your upload area (`Accept: application/json` answers JSON) |
| `POST /files/{mkdir,rename,delete}/uploads/{path}` | new folder (in `path`), rename (`name` field), delete |
| `POST /share` | the Android share target |
| `GET /manifest.webmanifest` | web app manifest (adds `share_target` when uploads are on) |
| `/status` | the addresses, QR codes and log lines, for the machine itself and for administrators |
| `/healthz` | unauthenticated, for Docker health checks |

## How the parts work

### EPUB metadata

EPUB is the main use, so OPDS entries and web pages show what is inside each book: title, authors, series and number, language and year. The series comes from Calibre's `calibre:series`
tags and EPUB 3 collections. Only the books on the page being shown are read (50 by default), never the whole library.

Results are cached in SQLite (WAL) keyed on path, size and modified time. A changed file is re-read, a damaged cache file is set aside and rebuilt, and deleting it is always safe. Books that
cannot be read fall back to their file name. Listing order is still by file name.

### The EPUB reader

The reader is epub.js, vendored with its licence in `pluteus/static/vendor/` (no CDN), with an interface built from the theme's own variables and classes.

- The dark/light choice is also kept in a cookie, so the site and the admin page (two ports on one address) show the same one.
- A book that brings its own font keeps it, unless the user chooses another. Colours are always the reader's, so the dark scheme stays readable.
- One centered page is about 50 rem. The choices are remembered in the browser.
- The first 24 px under the bar do nothing. A tap while a menu is open only closes it. Links in the book still work.
- On a touch screen the text is not selectable, so a tap on a word does not open the phone browser's word explanation (Chrome's Touch to Search).
- The book text follows the theme: `--pl-book-bg/-fg/-link/-font/-line` feed a `reader-content.css` that is loaded into the book's page. A theme replaces that file to restyle the text. It is
  re-applied live when the scheme changes.
- The page counting used for the percentage starts only after the first page is shown.

The reader is a convenience: the OPDS feed and plain downloads for Android reader apps are the main way to read. The progress API is `GET/PUT /api/progress/{root}/{path}` (JSON
`{locator, percent}`; same-site writes only).

### The comic reader

`reader-comic.js` shows one page at a time and uses no libraries. The zoom steps are the whole page, 50 / 65 / 80 % of the window's width, the full width, and 150 / 200 / 300 %.

What a file contains decides which archive it is, not its name: many `.cbr` files are renamed ZIPs. ZIP and TAR are read with Python's own libraries. RAR and 7z need `bsdtar` (libarchive):

- the Docker image installs `libarchive-tools` (about 2 MB);
- on Windows 10 and later the system `tar.exe` is bsdtar;
- on Linux it is the package `libarchive-tools` (Debian, Ubuntu) or `libarchive`.

For a ZIP the server reads the central directory once to list the pages: images only, natural order, without `__MACOSX`, dot files and `Thumbs.db`. The list is cached in the SQLite cache. One
entry per request then comes from `GET /cbz/{root}/{path}?page=N`. Pages are cacheable (ETag). A comic has at most 5000 pages.

Not built: two-page spreads, right-to-left, webtoon scrolling, page resizing, ComicInfo.xml titles.

### OPDS page streaming (PSE)

Each CBZ in an OPDS feed also carries an **OPDS-PSE v1.2** stream link, so apps that support it can read a comic page by page:

    <link rel="http://vaemendis.net/opds-pse/stream" type="image/png"
          href="/cbz/{root}/{path}.cbz?page={pageNumber}" pse:count="184" pse:lastRead="6" pse:lastReadDate="..."/>

- `{pageNumber}` is 0-based (as the spec says), on the same endpoint the web reader uses.
- `pse:lastRead` is 1-based and comes from the user's saved reading position, so an app can resume where the web reader stopped.
- The link `type` is always one the spec allows (jpeg/png/gif, from the first page). Clients decode by the real bytes, so WebP pages work.
- Pages are served as stored: `{maxWidth}` is not used.
- A comic whose page list cannot be read gets no stream link and stays downloadable.

It is built from the spec text and tested against it, but not yet tried in a real Android app. The first time a feed page lists its comics, each CBZ's page list is read once and cached. A full
page of 50 comics took about 2.2 s over SMB, and 22 ms afterwards.

### OPDS 2.0

The feeds under `/opds` answer in OPDS 2.0 (JSON) when the app asks for `application/opds+json`, or with `?format=opds2` in a browser. Otherwise they stay Atom feeds. Folders, rights,
paging, tags, series and comic page streaming are the same. With `thumbnails = true` books carry cover thumbnails (`/thumb/...`, a small JPEG made with Pillow and cached in
`data_dir`/`cache_dir`) in both kinds of feed: the cover of an EPUB, the first page of a comic.

### PDF

pdf.js is vendored under `static/vendor/pdfjs` and draws one page at a time. Range requests show page 1 of a big file before it has downloaded. It needs `blob:` in the CSP `style-src` (set).

### Music and video

- Tags are read only in the player; folder listings stay plain file names. Chapters come from the m4b chapter list or the ID3 CHAP frames of an mp3.
- An MKV gives its title, year, genre, comment, length and the `cover.jpg` attachment that videoredactor, mkvpropedit or ffmpeg write. They are read through the file's index, so the clusters
  are never touched.
- The next file plays in the same player on the same page, and full screen stays on. Browsers built on Android's WebView (TV Bro on a TV) want a press for every new video, and this avoids it.
- A file the page cannot take over this way opens its own page: a song, or a file with lyrics, chapters or subtitles where the other has none.
- In WebView browsers a movie without a cover gets a transparent poster, so no grey placeholder shows before it plays.
- Lock-screen controls (title, folder as album, skip, next/previous) go through the Media Session API. An 11-hour `.m4b` was tried in a desktop browser, not yet on a phone.
- Without the script the browser's own controls remain.

### Radio and TV

Without the relay, the server only reads the station file and never fetches the address: the browser plays the stream. Only the station pages get a CSP that lets media come from other
servers. hls.js is vendored for browsers that cannot play HLS themselves, and mpegts.js for MPEG-TS streams. The pickers search radio-browser.info and iptv-org from the browser.

A folder counts as a station folder when at least half of its files are stations. `?plain=1` opens it as an ordinary folder. A logo set by hand is made no larger than 512 pixels and saved
beside the station file as `Name.png` or `Name.jpg`.

### Subsonic

Nothing is scanned, built or kept: every call opens only the folders it needs, when the app asks.

- The artist list lists the folders above the artist level (27 letter folders for `Letter/Artist`). An artist lists its own folder.
- The alphabetical album lists and an app's full sync go artist by artist as far as the page they show. A next page carries on where the last one stopped.
- The random lists pick a few folders at random. What they leave out is in `mix.py`, shared with Shuffle and Random mix.
- What would need every folder opened is left out: the newest albums, album and song names in a search, the number of albums in the artist list, and a check that a folder at the artist level holds
  music. Artist names are searched, and their albums come along.
- **Supported:** ping, folders, indexes and directories, artists / artist / album / song, album lists, random songs, a simple search, cover art, lyrics (`getLyricsBySongId`), stars,
  playlists, stream and download with Range.
- Cover art is scaled down to the size the app asks for when Pillow is installed, else the original is sent.
- A music folder chosen in the app (`musicFolderId`) limits the artist and album lists, search, random songs and stars to that library.
- **Login:** the salted-token login with the app key, or an API key in apps that support it. The real password also works in apps that send it as `p`. Failed logins count against the same lock
  as the web login.
- The ticks in the **Music apps (Subsonic)** box are kept as `subsonic = false` on the `[[roots]]` entry, and `subsonic_uploads = false` in `[server]` for the upload folders.
- The Folder Redactor writes the `about.md` layout notes; Pluteus only reads them.

### Playlists

`playlists.py` holds what the web pages, the Subsonic calls and the `.m3u` files share. A playlist is a row in `state.sqlite3` with the songs as
library and path.

- The library checks every path each time a list is shown. A song that is gone or closed is left out and counted, and it stays in the list until the user
  takes it off. A song on a drive that is away is never taken off.
- A change from a page names the place and the address of the song. If another tab or an app changed the list, the server refuses with 409.
- An app sees only songs, in the libraries that music apps may see. Its `songIndexToRemove` counts in what it saw. The rest stays in the list when the
  app replaces it.
- `getPlaylists` opens no files: the number of songs is what is stored, and the duration is 0. `getPlaylist` checks the files and reads the tags.
- Many apps name every song in the address of one call. With `subsonic = true` the server therefore takes a request head of 256 KB instead of 16 KB.
  A proxy in front of it can have a lower limit. An app that supports `formPost` sends a form instead.
- The `.m3u` copies carry the line `#PLUTEUS-PLAYLIST`. Only files with that line are replaced or deleted. Their relative addresses go through the
  libraries as in WebDAV (`../../music/...`), so they do not show where a library is on the disk.

### The picture under the player bar

The shell plays everything with one media element, which sits in the panel `#sv` (`shell.js`). An item with `video` shows the panel. Full screen is `plScreenModes`
in `player-common.js`, shared with the movie player.

### Random mix

`mix.py` holds what a mix leaves out, and the pick. There is no index, so a pick goes down from the top of a library, one random folder at a time.

- It opens at most about 300 folders and looks for at most about 6 seconds. A library where nothing turns up, such as one with books, is tried less and less.
- The length of a song is read from the file and kept in the metadata cache. A song without a readable length stays in.
- `child` on a user and `kids_marker` in `config.toml` decide the audience. The desktop admin program and `pluteus user` do not change `child`: use the admin page or the file.

### Uploads

- An upload goes straight to a hidden temporary file in the user's folder and then takes its final name. It uses no memory buffer and no system temp folder, so it also works with a read-only
  container.
- Names are made safe for Windows: folders in a name are stripped, and `< > : " | ? *` and control characters become `_`. Trailing dots and spaces and leading dots are removed. `CON`, `NUL`,
  `COM1`... get a `_` in front. The length is capped with the extension kept.
- Limits are enforced while the bytes arrive. A refused file costs no disk and does not stop the other files in the same request.
- The config refuses an `uploads_dir` that overlaps a library, `data_dir`, `cache_dir`, `themes_dir` or the config file, and user names that cannot be folder names.
- Browsers differ on what they send with a share (no `Origin`). So the share route accepts a request the browser itself started (`Sec-Fetch-Site: none`).

### Kobo and KOReader

Kobo sync works the way Calibre-Web and Komga do it, and Pluteus never contacts the Kobo store. Covers are made from the EPUB when the Kobo asks, also with `thumbnails` off. KOReader identifies
a book by a hash of the file, so one position is stored per user and book hash.

The e-reader page uses no scripts or pictures and shows 30 entries a page, so it stays quick on e-ink. A Kobo's browser is sent there by itself after the login.

### WebDAV

Only OPTIONS, HEAD, GET and PROPFIND are answered. PUT, DELETE, MKCOL, COPY, MOVE and LOCK are refused. Files are always sent as downloads.

### The admin page on a phone

The admin pages use icons instead of words in the top bar on a phone; the tooltip and the screen-reader label carry the name. Every table becomes a list of small cards. On a wide screen the bar is two
rows with labels. The main site's bar follows the same pattern for Settings, Admin and Sign out.

### Docker

`Dockerfile` and `docker-compose.example.yml` were built and run on Docker Desktop (Windows, 2026-10-11) with a small sample library. The image was 191 MB and took about 20 s to build. Idle use was
about 77 MB of memory. Checked and passing:

- it runs as an unprivileged user (uid 10001), and the health check turns healthy;
- login, OPDS, EPUB metadata, downloads with Range, the reader page and the progress API answer through the published port;
- every packaged CSS, script, icon and theme file is inside the image;
- sessions and reading progress survive `docker restart`;
- users added from the host or from inside the container reach the running server within seconds.

A Windows folder mounted as `/data` also worked in a light test (20 writes, restart, integrity check ok), but was not stress-tested. A named volume is the safe default. Replacing a file can leave
a single-file mount pointing at the old one on Linux hosts, which is why the config **folder** is mounted.

The example compose file is hardened (`read_only`, `cap_drop: ALL`, `no-new-privileges`, limits).

### The Windows task

`tools\install-task.ps1` checks the config first and refuses a broken one. Then it registers a task that runs `python -m pluteus supervise`. The supervisor starts the server, appends its output to
the log, and starts it again after an exit. It puts the server in a Windows job object, so stopping the task stops the server too: Task Scheduler on its own left the server running.

The script gives LOCAL SERVICE what the server needs with `icacls` and lists each grant:

- modify on the config's folder, `data_dir`, `cache_dir`, `uploads_dir` and the log;
- read-only on the libraries and `themes_dir`.

It warns when Python or the Pluteus folder can be changed by accounts that are not administrators, because whoever can change those files decides what runs at the next boot. The server does not run
as SYSTEM by default: it reads untrusted archives, images and media.

- **Tested** (Windows 11, `-AtLogon`): install and start, health check, killing the server (back in about 13 s, logged), stopping the task (nothing left running, port free), removing it while it
  runs, refusing a broken config, refusing without administrator rights.
- **Not tested:** the two start-at-boot modes (LOCAL SERVICE and `-AsSystem`), the `icacls` grants, an actual reboot, and a real service account reading a network share.

## Speed

Nothing is indexed, so a folder costs the same however big the library is. The cost grows with the number of files in ONE folder.

- **Docker Desktop, libraries bind-mounted (2026-10-12):** the library roots and a big genre folder list in 40-55 ms. A comic folder of 918 files lists in about 40 ms.
- It took 0.6 s before listings read the size and date of only the 50 entries on the page. One system call per file costs about 0.7 ms across a Docker bind mount, where reading the names costs 7 ms
  for all 918.
- Sorting a folder by size or date still reads every file once (about 0.65 s for 918 files).
- **Over SMB:** feed times of 10-40 ms in a read-only smoke test against real libraries, including a 476-file folder.
- **50 real EPUBs over SMB:** about 1 s cold, 18 ms warm.
- **A 184-page graphic novel over SMB:** about 0.1-0.2 s per page.

A comparison with other servers is in [benchmark](benchmark/README.md).

## Windows notes

- All real paths use the `\\?\` form. Windows normally strips a trailing dot from folder names (`Lescroart, John T.` becomes `Lescroart, John T`), which makes such folders unreachable.
  `fs.longpath()` avoids that, and **must not call `os.path.abspath()` on absolute paths**.
- Docker Desktop on Windows reaches Windows drives through a file-sharing layer that costs about 0.7 ms per file stat. That is why listings read size and date only for the entries shown.
  Measured, it is fast enough.

## Icon and themes

The book icon (browser tab, home-screen icon, web manifest, sign-in card) is made from the owner's artwork of an antique leather book, with a gold-foil "P" stamped on the cover in perspective.
`tools/make_icon.py` rebuilds all sizes from the original picture. It needs Pillow; run it with `--debug` to see where the stamp lands:

    python tools/make_icon.py path/to/pluteus.jpg pluteus/static/icon

A theme can hide the logo on the sign-in card with `.pl-logo { display: none; }`.

## Not done yet

1. **More real devices before 1.0.** Tried so far: see [Apps that were tried](apps.md#apps-that-were-tried). Not tried yet, so tested only against
   their specifications and with test clients:
   - WebDAV in Explorer, Finder and Android file managers, PocketBook covers, and an iOS app;
   - KOReader sync, Kobo sync, OPDS 2.0 and its page streaming;
   - casting to a real Chromecast, audiobooks on a phone, and TV mode (`?tv=1`, remote-control keys) on a real TV.
2. **"Share to pluteus".** On one real phone (Chrome 154, Android 16, behind Caddy with a valid certificate) Chrome refused to install the app ("This app cannot be installed"), even for a
   bare-bones manifest. Other sites installed fine. The cause is unknown, so the Share-menu entry is unproven.
3. **Casting.** The server side and the web API are in; there is no button in the web pages yet.

| Casting step | What |
|---|---|
| next | "Play on…" in the player bar and on folder pages, the queue, Now Playing in the page |
| then | DLNA/UPnP devices (many TVs, receivers and speakers) |
| later | optional ffmpeg conversion for files a device cannot play; a way to find devices on the network instead of typing addresses |

Casting was checked against a stand-in for the library, and the pychromecast calls against the library's own signatures (version 14). Devices are listed by address on purpose: automatic discovery (mDNS, SSDP)
does not pass through Docker Desktop on Windows.
