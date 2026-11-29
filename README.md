# pluteus

**Screenshots and downloads:** [erlbon.github.io/pluteus](https://erlbon.github.io/pluteus/)

**Download:** [latest release](https://github.com/Erlbon/pluteus/releases/latest) for Windows (installer, or one exe to run from anywhere) and Linux (x86_64); or run it in Docker (`Dockerfile`, `docker-compose.example.yml`).

**Status:** released since 2026-10-13; feature complete, in daily use, being tested on real devices before 1.0. What changed in each release is in [CHANGELOG.md](pluteus/CHANGELOG.md). The full test suite runs before every push.

A small, filesystem-first book and comic server: browse your real folder tree, read it from an
OPDS app, download files, with per-user logins. Python, no Java, low memory, no scanning step.
Built as a light replacement for Ubooquity, for people who keep their library as plain folders on disk
(tested on about 10 TB of books and comics).

What comes after 1.0 (the random mix, then playlists) is in [docs/ROADMAP.md](docs/ROADMAP.md). Named after the *pluteus*, the sloping shelf or bookcase of a
medieval library. Pronounced "PLOO-tee-us".

## What you get

- **OPDS feeds** for reader apps (with page streaming for comics), and a **web UI** that shows the real folder tree.
- **Readers in the browser** for EPUB, comics (CBZ, CBR, CB7, CBT) and PDF, with reading progress per user; **viewers** for images, audio
  and m4b audiobooks, video, text, Markdown, CSV and zip files, and Office files (Word, Excel, PowerPoint, OpenDocument, RTF).
- **Per-user logins**, per-user folder access, `.adult`, `.private` and `.hidden` folder markers, and a personal
  **upload folder** per user (also from the Android share sheet).
- **Music and audiobooks:** a player with cover, tags (title, artist, album, year, genre), lyrics (plain or timed `.lrc`), chapters, bookmarks,
  speed and sleep timer, and the lock-screen controls of the phone.
- **More ways in**, all read-only and all switched off until you turn them on: **Subsonic** for music apps (Android Auto through them),
  **WebDAV** to mount the library as a drive, **KOReader** progress sync, **Kobo sync** for a Kobo's own reader, **OPDS 2.0** next to OPDS 1.2, and optional cover thumbnails for the feeds.
- **Per-user app keys** so no app has to store your real password, **favourites and "read next"** lists, and an optional **cover view** of folders.
- **Safe to put on the internet** behind HTTPS: login lockouts that escalate, known devices, same-site checks, a
  read-only view of your libraries (pluteus writes to a library only for the shared notes you switch on, `notes = "edit"` on a root).
- **Notes in folders:** a Markdown file next to what it describes (`artist.md`, `author.md`, `series.md`, `album.md`, `about.md`, `README.md`) shows on the
  folder page, links from the music player ("About") and becomes the biography in Subsonic apps; `artist.nfo`, `album.nfo` and Calibre's `metadata.opf`
  are read too. Notes have anchors, a contents list and front matter, never links to follow (the folders are the structure), and can be written in the browser (your own copy in your
  upload folder, or shared, if you allow it). See [docs/notes-format.md](docs/notes-format.md) and [docs/library-layout.md](docs/library-layout.md).
- A **web admin page** on a separate, local-only port: status, locks, users.
- Runs on **Docker** (hardened compose example included) or natively on Windows and Linux; skinnable themes.

## What it deliberately does not do

No library database, no search across the whole library (only a name match for Subsonic apps), no "recently added", no duplicate
detection, no online metadata lookups (it only reads the tags already inside your files), no HEIC conversion, no accounts for sign-up.
Cover thumbnails exist but are off until you switch them on, and are made from the files when someone asks, never in the background. Anything that would need scanning the
tree is left out on purpose: that lightness is the point. It is not a replacement for Nextcloud, Calibre or Jellyfin.

## Why filesystem-first

Library servers that index everything into a database flatten the folder tree and need long
rescans on a multi-terabyte library. pluteus does the opposite:

- the **folder tree is the catalogue**: every folder is one OPDS feed and one web page, read live
  with `os.scandir()` when you open it, so it works the moment it starts and never needs a rescan;
- numbering such as `3.23 - Vertigo` sorts naturally (3.9 before 3.10) and is hidden in display names;
- the only cache is a disposable SQLite one for the title, author and series read from the EPUBs on the page you are
  looking at; it is never a source of truth and can be deleted at any time.

## Run it

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
copy config.example.toml config.toml
.\.venv\Scripts\python -m pluteus hash-password          # paste the output into config.toml
.\.venv\Scripts\python -m pluteus check-config --config config.toml
.\.venv\Scripts\python -m pluteus serve --config config.toml
```

Then open `http://localhost:8080/` in a browser, or add `http://<host>:8080/opds` as a catalogue in
an OPDS reader (KOReader, Panels, Moon+ Reader, Librera...). Reader apps log in with HTTP Basic; browsers
get a login page and a session cookie.
Put it behind HTTPS (a reverse proxy such as Caddy) before exposing it beyond your LAN.

## Download (no Python needed)

Each [release](https://github.com/Erlbon/pluteus/releases) has **`Pluteus-Setup-<version>.exe`** (the Windows installer),
**`pluteus.exe`** (the same for Windows as one portable file) and **`pluteus-linux-x86_64.tar.gz`** (Linux, runs on most current
distributions). All are the same program as `python -m pluteus`.

**The Windows installer** needs no administrator rights: it installs for you alone (in `%LOCALAPPDATA%\Programs\Pluteus`) and adds
Pluteus to the Start menu. Pluteus then lives in the **tray** by the clock and starts when you log on (a tick in the installer and
in the icon's menu). It runs as you, so it reads your network shares (`\\server\share`) and mapped drives (`Z:`) as Explorer does,
which a service started at boot cannot. Click the icon to open Pluteus; right-click for the menu: Open Pluteus, Admin page,
Start when I log on, Show the log, Quit Pluteus. The server is started again if it ever stops, and its output goes to
`pluteus.log` in the settings folder. On the first start a page opens in your browser to make the administrator account.
Windows Firewall asks the first time whether other devices may reach it: tick **Private networks**. To update, run the newer
setup over the old one (the admin page links to it when the update check is on). For a server that starts at boot with no one logged on, see `tools\install-task.ps1` in
[docs/running.md](docs/running.md) (and mind the note there about network shares).

**Where your settings and data live.** The installer asks for the settings folder: settings, users, reading positions, uploaded
files and the daily backups all go there. The standard place is `%APPDATA%\Pluteus`, inside your Windows profile, so reinstalling
Windows loses it. Pick a folder on a data drive instead (for example `F:\Pluteus`) and it survives: after reinstalling Windows, run
the setup again and pick the same folder; the `config.toml` there is used as it is. Another folder than the standard one is kept in
your `PLUTEUS_HOME` variable. Uninstalling never removes the folder or the variable. If the drive is missing at logon (a USB disk,
a share that connects late), the tray waits for it instead of starting a new set-up.

To move an existing settings folder: quit Pluteus, move the folder, and in its `config.toml` change `data_dir` and `uploads_dir`
to `"data"` and `"uploads"` if they are full paths into the old folder (relative paths are read from the folder `config.toml` is
in, and a new install writes them that way). Then run the setup and pick the new folder.

**Or just run it** (double-click `pluteus.exe`, or `./pluteus`): the first time it asks for an administrator name and a password (on
Windows on a page in your browser, on Linux in the terminal; you type it, it is not shown), saves its settings in your own settings folder (`%APPDATA%\Pluteus` on Windows, `~/.config/pluteus` on Linux),
starts, and opens the admin page in your browser, where the **Libraries** tab adds your book and comic folders with a folder picker.
After that, running it again just starts the server. Other commands: `pluteus share FOLDER` (below) and `pluteus serve --config config.toml`. They are **not code-signed**, so Windows SmartScreen may warn on the first run ("More info",
then "Run anyway"). RAR and 7z comics (CBR, CB7) need `bsdtar` (built into Windows 10 and later; `libarchive-tools` on Debian and
Ubuntu). Docker stays the recommended way to run a permanent server. The Linux download includes a systemd unit.

## Adding a library

On the admin page (`http://localhost:8101/`, once `admin_port` is set), the **Libraries** tab lists your libraries and adds or removes
them: type the folder, or press **Browse folders** to pick it (the picker works for a browser on the same computer, which is the case
for the Windows and Linux programs; it only ever lists folders). A new library is in use at once and users whose folders are set to
"All folders" see it straight away. Pluteus never writes to a library folder. **In Docker** the folder must also be mounted into the
container (a `volumes:` line in `docker-compose.yml`); type the path *inside* the container, e.g. `/library/music`, or set
`library_bases = ["/library"]` in `config.toml` to get the picker below your mounted folders.

## Quick share (no config file)

```powershell
python -m pluteus share D:\Photos                 # read-only, open to anyone on this network
python -m pluteus share D:\Photos --private       # only people who scan the QR code get in
python -m pluteus share D:\Photos --upload        # guests may upload into ~/Pluteus uploads (implies --private)
```

It serves the folder(s) at once, prints the address and a **QR code** (scan it with a phone on the same Wi-Fi), and stops when you press
Ctrl+C. Nothing is written to the shared folders; uploads go to a separate folder (`--upload DIR` to choose it) and the session data
lives in a temporary folder that is deleted on exit. The default is open and read-only; `--private` makes the QR code carry a one-time
access link, which stops working when the share stops. Options: `--port N` (first port to try), `--address IP` (if the computer has
several network addresses and the first is the wrong one), `--no-qr`. For a permanent library with accounts, use the config file.

## Admin page (web, local network only)

Set `admin_port` (and, in Docker, `admin_host = "0.0.0.0"`) and pluteus also serves an **admin page** on that **second port**.
It works in Docker, on Linux and on Windows alike, with nothing to install on the machine you browse from.

- **Reach:** `http://<server>:<admin_port>/`. It is a separate listener, so a reverse proxy that routes only the main port
  (Caddy, nginx) never exposes it. **Never route or forward this port to the internet**; in Docker publish it on the
  LAN address only (`"<lan-address>:8101:8101"`). The page says so at the bottom of every screen.
  An administrator who opens the main site directly on the local network (not through a proxy) sees an **Admin** link
  in the top bar, pointing at the same host name or address on the admin port (publish it under the same number as
  `admin_port`). Through the public address the link never appears.
- **Services:** a box on the Status page lists which optional servers are on or off (Subsonic, WebDAV, KOReader sync, cover thumbnails, uploads), the `config.toml` line that switches each one on, the address apps use, and how many users have an app key.
- **Update and security check (opt-in):** with `update_check = true` the admin server asks GitHub at startup and then once a day (when the Status page is next opened), in the background,
  for the newest release tag and for published security advisories of `update_repo` (default `Erlbon/pluteus`). A dot beside the version
  is green (up to date), yellow (a newer version exists; update with `git pull` and a rebuild), grey (could not check) or red, with a red
  notice on top, when a published advisory names your version as vulnerable. Nothing about your library or users is sent. For the
  maintainer: a red flag is raised by publishing a GitHub security advisory (repository, Security, Advisories) with the affected
  range, for example `< 0.3.2`, and the patched version.
- **Who:** only users with `admin = true` (off for everyone by default; set it with `user add NAME --admin`,
  `user set NAME --admin`, in `config.toml`, or from the desktop app). Signing in is the browser's own login prompt; wrong
  passwords are counted by the same throttle as the main site, and every change needs a same-site request.
- **Status:** version and uptime, the optional services, where the state lives and its backups, and counts of users,
  sessions, known devices and locked names, with a link to the About page.
- **Libraries:** every library folder (ok, slow, low on disk, not available, or yellow **"empty: drive not mounted?"** when a whole library is empty, as happens in Docker when a drive was missing at container start; the library's own page then says its drive may not be reachable), and the free disk, with **Remove**, the
  **Add a library** form with the folder picker, and the **Uploads** box (the upload folder, its disk space, the per-user limit
  and what each user has stored).
- **Debug:** switch request logging on for 15 minutes, read what the site was asked, download the diagnostics for a bug report.
- **About:** the version and update state, the licence, credits (the radio and TV directories and the bundled libraries, each with
  its licence file) and the whole changelog, one fold-out per version with the running one open. The changelog ships inside the
  package (`pluteus/CHANGELOG.md`), so it works offline and in Docker.
- **On a phone** the admin pages use icons instead of words in the top bar (Status, Libraries, Security, Users, Debug, the link to
  the other site, contrast, Sign out; the tooltip and the screen-reader label carry the name) and every table becomes a list of
  small cards. On a wide screen the bar is two rows with labels. The main site's bar follows the same pattern for Settings, Admin and
  Sign out.
- **Security:** the accounts with wrong passwords or locks, with **Clear** to lift a lock at once; the **known devices**
  (browsers that have signed in, with first and last seen and the last address) with **Forget**; and **Sign out
  everywhere** for a user (every session and known device, and remembered reader-app logins), for when a password may
  have leaked.
- **Users:** add, change a password, choose folders and rights, remove. It uses the same checked editor as the command
  line, so a bad change is refused with the reason and nothing is written; you cannot remove yourself or the last admin.
  Changes reach the running server within a few seconds. Other settings live in `config.toml` and need a restart.
- **First admin** (before there is a page to sign in to), in Docker:
  `docker compose exec pluteus python -m pluteus user set NAME --admin --config /config/config.toml`.

## Admin app (a window, Windows) and users (command line)

**`python -m pluteus admin`** (or `pluteus-admin`, which pip installs next to it) opens a small window, standard library only:

- **Users:** add a user, change a password, choose which folders a user may open, adult access and the personal upload
  folder, remove a user. Passwords are typed twice and hashed on the spot.
- **Config file:** the whole `config.toml` as text, with **Check** (is it valid?), **Save** (validated first, the old file
  is kept as `config.toml.bak`) and a warning if the file changed on disk since you opened it.
- It edits the **file**, not the running server, so nothing extra is exposed to the network or the internet. Point it at
  the server's config through a network drive (for the Docker setup: `...\pluteus\config\config.toml`); it remembers the
  last file. A running server picks up user changes within seconds; other settings need `docker compose restart pluteus`.

The same user commands are available without a window, which edits `config.toml` in
place (your comments are kept, the old file is saved as `config.toml.bak`, and an edit that would make
the config invalid is refused before anything is written).

```powershell
python -m pluteus user list   --config config.toml
python -m pluteus user add    alice --config config.toml --all-roots --adult  # asks for a password (min 8 chars)
python -m pluteus user add    guest  --config config.toml --roots books
python -m pluteus user set    guest  --config config.toml --roots books,comics   # or --all-roots
python -m pluteus user set    alice --config config.toml --password / --adult / --no-adult / --upload / --no-upload
python -m pluteus user remove guest  --config config.toml                      # asks to confirm (or --yes)
```

A running server picks up **user** changes within about two seconds, with no restart, and a removed
or changed user stops working immediately. Other settings (roots, port, ...) still need a restart.
`--password-stdin` reads the password from stdin for scripts.

**TOML scoping:** a key belongs to the `[table]` header above it. Keep all settings in `[server]`; a setting
typed under `[[roots]]` or `[[users]]` is refused with an error instead of being silently ignored.

## App keys (for apps, read only)

On the admin page, Users, Edit, **Make a key** gives a user one key for apps. It is the password (with the user name) in **reader apps
over OPDS** (PocketBook, Moon+ ...), in **music apps** (Subsonic), in **KOReader sync** and for **WebDAV**, so no device has to store the
real password. A key can only read: no uploads, no changes, no admin page, and it cannot start a web session. Making a new key or
revoking it stops every app using the old one at once.

## Music apps (Subsonic API)

**Where the keys live:** an app key is kept in clear text in `state.sqlite3` (the token logins of Subsonic and KOReader cannot work from a hash), and so also in the daily copies in `backups/`. It is never shown again after it is made, never written to the log, and can only read. Protect `data_dir` like a password file, and revoke a key from the admin page if a backup leaves your hands.

Switch on `subsonic = true` in `[server]` and music apps that speak the **Subsonic / OpenSubsonic** API (Symfonium, Tempo, Substreamer,
DSub, Ultrasonic ...) can browse and play the audio files, **Android Auto through such an app included**. Read-only, over the same
folders and rights as the web site (`roots`, `.private`, `.hidden`, `.adult`).

- **Which libraries:** every library is seen by music apps until you untick it in the **Music apps (Subsonic)** box on the admin
  page's Libraries tab (kept as `subsonic = false` on that `[[roots]]` entry, and `subsonic_uploads = false` in `[server]` for the upload
  folders). Untick the libraries without music: each ticked one is searched for albums. In use at once, no restart; the web site and the
  other apps are not affected.

- **Login:** the app key of the user (see App keys above), shown once when it is made. Use it as the password (the salted-token login
  works) or, in apps that support it, as an **API key**; the real password also works in apps that send it as `p`. Failed logins count
  against the same lock as the web login. The key opens nothing but this read-only API and can be revoked.
- **Server address in the app:** the same address as the web site (with `base_path` if you use one), for example `https://example.org/pluteus`.
- **How folders are read:** the folder hierarchy is everything; nothing is scanned, built or kept, and nothing is guessed: the folders
  say how they are arranged. A folder's `about.md` may say in its front matter where the artists are below it, for example
  `layout: letter/artist/album` in `0 - Bands/about.md`, `layout: country/artist/album` in `1.5 - Hip-hop/about.md`, `layout: album`
  in a compilations folder (each album folder is then its own artist). A nearer note wins, so one library can mix depths. Without a
  note, the library's `artist_level` counts from the top (`1`, the default, reads the top folders as artists; set on the `[[roots]]`
  entry). The folders inside an artist folder that hold songs (directly, or in disc folders such as `CD1`) are its albums; a folder
  with `album.md` is an album also when its songs sit two folders down (a box set of albums in disc folders); loose songs in an
  artist folder are an album under the artist's name. The Folder Redactor writes these notes; pluteus only reads them, and only in the
  folders it opens anyway (and the `about.md` of each top folder). Every call
  opens only the folders it needs, when the app asks: the artist list lists the folders above the artist level (27 letter folders
  for `Letter/Artist`), an artist lists its own folder, the alphabetical album lists and an app's full sync go artist by artist as
  far as the page they show (a next page carries on where the last one stopped), and the random lists pick a few folders at random.
  What would need every folder opened is left out: the newest albums, album and song names in a search (artist names are
  searched, and their albums come along), the number of albums in the artist list (shown when the artist is opened), and a check
  that a folder at the artist level holds music. Tags (title, track, year, genre) come from the files, cached. Cover art is the picture inside the file, else `folder.jpg` / `cover.jpg` in the folder. A folder's own `folder.jpg` / `cover.jpg` / `front.jpg` is also shown at the top right of its page in the web UI, and a file added or removed there is noticed on the next refresh.
- **Supported:** ping, folders, indexes and directories, artists / artist / album / song, album lists, random songs, a simple search,
  cover art (scaled down to the size the app asks for when Pillow is installed, else the original), stream and download (Range works; no
  transcoding). A music folder chosen in the app (`musicFolderId`) limits the artist and album lists, search, random songs and stars to that
  library. **Stars** are your **Favourites**: starring a song, album or artist in an app puts it on the same shelf as the heart in the web pages
  (and the other way round), the app shows the heart on starred items with the time it was given, and the **Starred** album list holds the starred albums.
  **Lyrics** (OpenSubsonic `getLyricsBySongId`): timed lines from a `.lrc` file or the tag, else the plain text. A top-level folder named `Radio` (for station files) is not shown among the artists; its `.m3u`, `.pls` and `.url` station files (in it and one folder down) are the app's **internet radio** list instead. Playlists, scrobbling and the like are
  answered with empty results.

## WebDAV (mount the library as a drive)

`webdav = true` in `[server]` serves the library read-only at `/dav/`: Windows Explorer (Map network drive, or "Add a network location"),
macOS Finder (Connect to Server), Android file managers, Kodi and VLC can browse and open the files. Login is the normal user name
and password (Basic; use HTTPS when it is reachable from outside, Windows refuses plain HTTP over the internet). It shows what the web
listing shows, with the same folders, rights and markers (`roots`, `.private`, `.hidden`, `.adult`). Only OPTIONS, HEAD, GET and
PROPFIND are answered: PUT, DELETE, MKCOL, COPY, MOVE and LOCK are refused, so nothing can be written. Files are always sent as downloads.

## KOReader progress sync

`kosync = true` in `[server]` lets **KOReader** devices (PocketBook, Kobo, Kindle, Android ...) keep their reading position here and
continue on another device. Make a key for the user on the admin page (the same key as for the music apps). In KOReader: Tools,
Progress sync, Custom sync server, the server address ending in `/kosync`, then Login with the user name and the key as the password.
KOReader identifies a book by a hash of the file, so this stores one position per user and book hash: it syncs KOReader with KOReader
and is not connected to the progress of the web readers. Not tried on a real device yet.

## Kobo sync (a Kobo's own reader)

`kobo = true` in `[server]` lets a **Kobo e-reader with its normal software** (no KOReader needed) use pluteus as its library: the
books on your **Read next** list appear in the Kobo's library with their covers, titles, authors and series, download on the Kobo,
and the Kobo's reading position is kept here, so a reset or second Kobo picks it up. It works the way Calibre-Web and Komga do it.

1. Make an app key for the user on the admin page (Users).
2. Connect the Kobo to a computer by USB and open `.kobo/Kobo/Kobo eReader.conf` (the `.kobo` folder is hidden). Under
   `[OneStoreServices]` change the line `api_endpoint=https://storeapi.kobo.com` to
   `api_endpoint=https://<your pluteus address>/kobo/<app key>`, save, and eject the Kobo.
3. Put books on your Read next list (the + button next to a book or folder in the web listing), then tap **Sync** on the Kobo.

What is synced is the **Read next** list, never the whole library: each EPUB on it, and the EPUBs directly inside a folder on it (up to
100 per folder, 500 in all). `.kepub.epub` files go to the Kobo as Kobo EPUBs (the Kobo's faster reader with page numbers and
statistics), other EPUBs as EPUB. A book taken off the list leaves the Kobo at the next sync; a book removed on the Kobo stays off it until
you put it on the list again. Covers are made from the EPUB when the Kobo asks (thumbnails need not be switched on). Reading positions are
kept per user and book for Kobo devices: like KOReader sync they are separate from the web readers.

Good to know: the address carries the key, so treat it like a password (revoking the key ends it). The Kobo must reach the address: over
the LAN (`http://<server>:<port>`) or your public HTTPS address; behind a proxy set `trust_proxy = true` so the addresses pluteus
gives the Kobo use the public name. pluteus never contacts the Kobo store, so while a Kobo is pointed here its own store purchases,
wishlist and Kobo account do not sync (put the original `api_endpoint` line back to return). Not tried on a real device yet.

## The e-reader page (no app, no cable)

`/ereader` (or just `/e`, quicker to type on an e-reader keyboard) is the library as plain pages for the **built-in web browser of an
e-reader**. On a Kobo: Settings, Beta features, Web browser, then open your pluteus address and sign in once: a Kobo is sent to this
page by itself. At the top are the books you left unfinished in the web readers on your phone or PC ("Pick up where you left off"), then
your Read next list, then the libraries; folders open like a drive, and tapping a book downloads it: the Kobo asks to download it and puts
it in its library. No scripts or pictures, big rows, 30 entries a page, so it stays quick on e-ink. Always on; it shows what the web listing
shows to that user. It does not carry your place in a book over to the Kobo: the Kobo's own reader starts the book from the beginning.
This route needs no cable and no file edits on the Kobo, so it suits any model.

## OPDS 2.0

The OPDS feeds under `/opds` answer in **OPDS 2.0 (JSON)** when the app asks for `application/opds+json` (or `?format=opds2` in a
browser); otherwise they stay the familiar Atom feeds, so existing apps are not affected. Same folders, rights, paging, tags, series and
comic page streaming. With `thumbnails = true` books carry **cover thumbnails** (`/thumb/...`, a small JPEG made with Pillow and cached in `data_dir`/`cache_dir`) in both the Atom and the JSON feeds: the cover of an EPUB, the first page of a comic. (The page-streaming link follows the OPDS-PSE extension; it is not yet tried against an app that reads it.)

## Endpoints

| URL | What |
|---|---|
| `/` | web: list of your roots |
| `/browse/{root}/{path}` | web: folder listing, paged |
| `/opds`, `/opds/{root}/{path}` | OPDS 1.2 navigation / acquisition feeds, paged (`?page=N`) |
| `/dl/{root}/{path}` | download, with `Range` support |
| `/opds-shelves/favourite`, `/opds-shelves/next` | OPDS feeds of a user's favourites and read-next lists |
| `/rest/{name}` | Subsonic / OpenSubsonic API (`subsonic = true`) |
| `/dav/{root}/{path}` | read-only WebDAV (`webdav = true`) |
| `/kosync/...` | KOReader progress sync (`kosync = true`) |
| `/kobo/<app key>/...` | Kobo sync for a Kobo's own reader (`kobo = true`) |
| `/ereader`, `/e` | the library as plain pages for an e-reader's web browser |
| `/thumb/{root}/{path}?w=N` | cover thumbnail (`thumbnails = true`) |
| `/cover/{root}/{path}` | the picture of a song or a folder (player, folder page) |
| `/api/shelf/...`, `/api/bookmarks/...`, `/api/progress/...` | per-user JSON for the pages |
| `/healthz` | unauthenticated, for Docker health checks |

## Apps tried on real devices

| App | Result |
|---|---|
| **PocketBook Reader, Android** (2026-10-08/10) | Browses nested folder feeds, downloads EPUBs, logs in. **Login must be entered in the app's own username/password fields.** Credentials embedded in the URL (`http://user:pw@host/opds`) are NOT sent by the app, so the server answers 401. Anonymous access (`anonymous_user`) also worked. CBZ and title/author display not yet checked. |
| **PocketBook Reader, Android, over HTTPS from outside** (2026-10-15) | The app sent no login at all to the public address. The app key in the address (`<site>/k/<app key>/opds`) works. |
| **Tempo** (Subsonic, Android phone, 2026-10-13) | Browses and plays; seeking and next track work. |
| **Ultrasonic through Android Auto** (Subsonic, 2026-10-17) | Starts and plays in the car. Two bugs found there were fixed the same day: the artist list showed folders without music, and the cover stayed on the first song. |
| **Kodi on Google TV over WebDAV** (confirmed 2026-11-04) | Works as a WebDAV source. |
| **TV Bro browser on Android TV** (TCL Google TV, 2026-11-04) | Signs in, lists the libraries and folders, plays an MP4 video and live IPTV channels. Before playback started the browser showed a grey placeholder picture (fixed in 0.9.15 with a transparent poster); a folder of videos now plays through with one press (0.9.16). Both fixes came after this test. |
| KOReader, other OPDS apps, iOS apps; WebDAV in Explorer, Finder or Android file managers; other Subsonic apps | Not tried yet. |

Apps that drop URL credentials and have no login fields can use `anonymous_user` (LAN only, restricted user).

## Docker

Docker and a native install are equally supported: **[docs/running.md](docs/running.md)** compares them and has the steps for
both (including moving from one to the other).

`Dockerfile` + `docker-compose.example.yml` were built and run on Docker Desktop (Windows, 2026-10-11) with a small
sample library. Checked and passing: the image builds (191 MB, about 20 s); it runs as an unprivileged user
(uid 10001); healthcheck turns healthy; login, OPDS, EPUB metadata, downloads with Range, the reader page and the
progress API all answer through the published port; every packaged CSS, script, icon and theme file is inside the
image; sessions and reading progress survive `docker restart`; users added from the host or from inside the
container (`docker exec ... python -m pluteus user add ...`) reach the running server within seconds. Idle use
is about 77 MB of memory.

Setup notes:

- In `config.toml` set `host = "0.0.0.0"` and `data_dir = "/data"`, and use the container paths of the mounts.
- `/data` (state, metadata cache, backups) needs a volume, or sessions and progress are lost on recreate. A named
  volume is the safe default. A Windows folder mounted there also worked in a light test (20 writes, restart,
  integrity check ok), but that was not stress-tested.
- Mount the config **folder** (`./config:/config`), not the single file: replacing a file can leave a single-file
  mount pointing at the old one on Linux hosts (known Docker behaviour; not seen on Docker Desktop for Windows).
- **Speed (measured):** on Docker Desktop for Windows with the libraries bind-mounted read-only, a folder feed takes
  roughly 40 to 50 ms, and a folder of 900 comic archives about 40 ms warm (listings read size and date only for the
  entries on the page). The cost grows with the number of files in ONE folder, not with the size of the library.

## EPUB metadata

EPUB is the main use, so OPDS entries and web pages show what is inside each book: title, authors,
series and number (Calibre `calibre:series` tags and EPUB 3 collections), language and year. Only the
books on the page being shown are read (50 by default), never the whole library. Results are cached in
SQLite (WAL) keyed on path + size + modified time: a changed file is re-read, a damaged cache file is set
aside and rebuilt, and deleting it is always safe. Books that cannot be read fall back to their file name.
Measured on 50 real EPUBs over SMB: about 1 s cold, 18 ms warm. Listing order is still by file name.

## Access control

- **Per user:** `roots = ["books", "comics"]` lists the roots a user may open; `roots = ["*"]` means every root, also
  ones added later. **No list means no folders**: a new user starts with access to nothing and you grant it
  (the admin page, the desktop app and `user add --roots ... | --all-roots` all make you choose). A server started with
  such a user prints a warning.
- **Adult folders:** put an empty file named `.adult` (configurable) in any folder; it and everything
  below it is hidden from users without `adult = true`, in feeds, pages and direct URLs (404).
  Works at any depth, so an adult imprint can sit inside a mainstream publisher folder.
- **Private folders:** put an empty file named `.private` in a folder: it and everything below it is for users with
  `admin = true` only. Everyone else gets a 404 for it, in feeds, pages and direct URLs, `adult = true` included. Who is
  an administrator is set in the admin panel, like `adult`. To let other users in as well, write their names in the file,
  one per line (or comma separated, `#` starts a comment); administrators never need to be named. Nested `.private`
  files must all allow the user.
- **Unlisted folders:** a `.hidden` file leaves the folder out of its parent's listing and the OPDS feeds. Anyone
  with the link can still open it. Names written inside (same format) still see it listed; an empty file names nobody.
- Marker files are checked once a minute per folder, never indexed. Changes show within about a minute. The file
  names are settings (`adult_marker`, `private_marker`, `hidden_marker`).
- **Password guessing (for a server on the internet):** 5 wrong passwords for one user name within 5 minutes lock that name,
  and every further lock of the same name is 6 times longer (5 minutes, 30 minutes, 3 hours, then 6 hours at most). A name
  left alone for a day, or with a good login, starts again from the short lock. Every new lock is logged
  (`login for 'name' is locked for ... s ... (lock number N)`), never the guesses.
  - **Known devices:** a browser that has logged in as that user before keeps a device cookie (a year; only its hash is
    stored; forgotten when the password changes). Its mistakes count only against that device (5 per 5 minutes) and a
    locked account does not stop it, so someone hammering your name cannot keep you out of your own browser.
  - **Reader apps:** credentials that verified once are let through (14 days) while the name is locked; new guesses are not.
  - **Behind Docker Desktop's NAT** every visitor looks like one private address, so there is no per-address limit then; the
    per-name lock and the device rule do the work. A restart of pluteus clears all locks.
  - Use a long password for any account that is reachable from the internet: 8 characters is the minimum, not the goal.
- **Hardening:** path segments are validated (no `..`, no `/`, and on Windows no `\` or `:`);
  the real path (symlinks, junctions) must stay inside the root; only configured file
  extensions are served; hidden and excluded items are indistinguishable from missing ones.

## Favourites and Read next

A **star** and a **+** on every file and folder (in the list and in the cover view) put it on the user's *Favourites* or *Read next* list.
Both are boxes on the home page below "Pick up where you left off"; *Read next* is in the order you chose (arrows to move) and a book
that reaches the end leaves it by itself. Stored per user in `state.sqlite3`. Entries that were moved, deleted or hidden are skipped, never
shown. They are also OPDS feeds (`/opds-shelves/favourite` and `/opds-shelves/next`, listed at the top of the library when they hold something).

## Cover view

**Off until you switch it on:** put `thumbnails = true` under `[server]` in `config.toml` and restart. That switches on the cover links in
the OPDS feeds (reader apps show covers) and the cover view below. With it off, no thumbnail is made or offered anywhere.

In Settings, *Folders are shown as* **Covers** (or the *List / Covers* switch above any folder for a single visit) shows a tile with a
cover for each book: the cover of an EPUB, the first page of a comic, the picture of a song, and the picture itself for a JPG, PNG, WebP or GIF; other files and folders show their type icon.
The pictures are small JPEGs made on the first view (Pillow) and cached.

## Windows notes

- All real paths use the `\\?\` form. Windows normally strips a trailing dot from folder names
  (`Lescroart, John T.` becomes `Lescroart, John T`), which makes such folders unreachable;
  `fs.longpath()` avoids that, and **must not call `os.path.abspath()` on absolute paths**.
- Docker Desktop on Windows reaches Windows drives through a file-sharing layer that costs about 0.7 ms per file
  stat, which is why listings read size and date only for the entries shown. Measured, it is fast enough.

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

The tests (about 650) build a fake library in pytest's `tmp_path`: login and sessions, throttling, per-user
roots, natural order and paging, sorting, display names, exclusions, the adult marker, path traversal (including
Windows short names), Range downloads, the readers, the viewers, and a folder whose name ends in a dot. A
read-only smoke test against the real libraries over SMB showed feed times of 10-40 ms, including a 476-file folder.

The tests that drive a real browser (`tests/*_browser.py`: the readers, the player) skip themselves unless Playwright and
Google Chrome are there: `.\.venv\Scripts\python -m pip install -e ".[dev,browser]"`. On GitHub a separate job runs them
and fails if one is skipped.

**Pinned builds.** The downloads and the Docker image are built from exact files: the Python packages from
`requirements.lock` (the image) and `requirements-build.lock` (the release jobs: the same versions plus pytest and
PyInstaller), installed with `pip --require-hashes`; the Docker base images by digest; the GitHub actions by commit. To
move to newer packages: `py -3.12 tools/make_lock.py --work <an empty scratch folder>`, run the tests, commit both files.
The comments in `Dockerfile`, `tools/linux-build/Dockerfile` and `.github/workflows/` say how to move the other pins.

**Speed on the server (Docker Desktop, libraries bind-mounted, 2026-10-12):** the library roots and a big genre folder
list in 40-55 ms; a comic folder of 918 files lists in about 40 ms (it took 0.6 s before listings read the size and date of
only the 50 entries on the page: one system call per file costs about 0.7 ms across a Docker bind mount, where reading the
names costs 7 ms for all 918). Sorting a folder by size or date still reads every file once (about 0.65 s for 918 files).
Nothing is indexed, so a folder costs the same however big the library is.

## Design rules (from the owner)

- **Filesystem first.** Folders are read live from disk; there is no library-wide index, so nothing to rescan or
  corrupt, and no feature that needs one (global search, "recently added", duplicate detection) is planned.
  Folder listings can be sorted by name, type, size or modified date: that reorders the one folder being shown.
- **Light.** No new daemons or heavy dependencies; state is a few small SQLite files that are safe to lose.
- **Skinnable.** Every page and both readers are styled by CSS variables and replaceable theme files, which
  reload without a restart.
- **Behind a proxy.** `base_path` works whether the proxy strips the prefix or not; `trust_proxy`,
  `allowed_hosts` and `cookie_secure` cover HTTPS termination in front of it.

## Not yet (planned)

1. More real devices before 1.0. Tried so far: PocketBook over OPDS, Tempo, Ultrasonic through Android Auto, Kodi over WebDAV, and the web pages in TV Bro on Android TV (see
   "Apps tried on real devices"). Not tried yet, so tested against their specifications and with test clients only: WebDAV in Explorer /
   Finder / Android file managers, PocketBook covers, KOReader progress sync, OPDS 2.0 and its page streaming, an iOS app, casting to a
   real Chromecast, audiobooks on a phone, and TV mode (`?tv=1`, remote-control keys) on a real TV.
2. "Share to pluteus": on one real phone (Chrome 154, Android 16, a dynamic-DNS address behind Caddy with a valid certificate) Chrome refused to
   install the app ("This app cannot be installed"), even for a bare-bones manifest, while other sites installed fine. Cause unknown, so the
   Share-menu entry is unproven. A home-screen shortcut and uploads from the page itself work.
3. Left out on purpose: global search, a "new" shelf (both need an index), transcoding, a docked mini-player, Subsonic playlists.

## Icon

The book icon (browser tab, home-screen icon, web manifest, sign-in card) is made from the owner's artwork of an
antique leather book, with a gold-foil "P" stamped on the cover in perspective. `tools/make_icon.py` rebuilds all
sizes from the original picture (needs Pillow; run with `--debug` to see where the stamp lands):

    python tools/make_icon.py path/to/pluteus.jpg pluteus/static/icon

A theme can hide the logo on the sign-in card with `.pl-logo { display: none; }`.

## Reading in the browser (EPUB)

Every EPUB in a folder listing has a **Read** link. The reader is epub.js (BSD-2-Clause, vendored with its licence
in `pluteus/static/vendor/`, no CDN) with an interface built from the theme's own variables and classes:

- contents menu, text size, font, line spacing, paged or scrolling layout, full screen, dark/light toggle (the choice is also kept in a cookie, so the site and the admin page, two ports on one address, show the same one);
- **font and line spacing are the book's own** by default (a book that brings its own font keeps it, headings and text alike); Serif, Sans-serif, Theme default and Tight / Normal / Loose in Reading settings replace the book's choice. Colours are always the reader's, so the dark scheme stays readable;
- **page width:** one centered page (about 50 rem, a comfortable line length) is the default, even on a wide screen;
  "Two pages" in the settings menu shows a spread on wide screens. The choice is remembered in the browser;
- keys (arrows, page up/down, space), the **mouse wheel** (one page per wheel turn or touchpad swipe in the paged layout; in the scrolling layout the wheel scrolls, and Ctrl + wheel stays the browser's zoom), swipes, and **taps from top to bottom** so either thumb reaches: the upper third goes back a page, the rest goes forward (the bars always stay) (the first 24 px under the bar do nothing, a tap while a menu is open only closes it, links in the book still work; in the scrolling layout a tap turns nothing). **On a touch screen the book's text is not selectable**, so a tap on a word does not open the phone browser's word explanation (Chrome's Touch to Search); with a mouse it stays selectable for copying;
- **reading progress is saved per user on the server**, so a book opens where you stopped, on any device, and
  the home page shows "Pick up where you left off" for unfinished books;
- the book text follows the theme: `--pl-book-bg/-fg/-link/-font/-line` feed a `reader-content.css` that is loaded
  into the book's page. A theme replaces that file to restyle the text itself, and it is re-applied live when the
  scheme changes. Book scripts never run (the book's page is sandboxed), and the page counting used for the
  percentage starts only after the first page is shown.

The reader is a convenience: the OPDS feed and plain downloads for Android reader apps are the main way to read.
The progress API is `GET/PUT /api/progress/{root}/{path}` (JSON `{locator, percent}`; same-site writes only).

## Reading comics (CBZ, CBR, CB7, CBT)

Every comic archive (`.cbz`, `.cbr`, `.cb7`, `.cbt`) has a **Read** link too: a deliberately simple one-page-at-a-time reader (no libraries, `reader-comic.js`).
**Zoom levels** (the fit button, or `+` `-` `0` `F`, or Ctrl + wheel): the whole page, 50 / 65 / 80 % of the window's width, the
full width, and 150 / 200 / 300 %; a zoomed page scrolls (drag with the mouse to pan) and the choice is remembered.
**Mouse wheel**: scrolls a page taller than the window, and a new push at its end (or the wheel on a whole page) turns the
page. Arrows, Space and Page Up / Down (Space scrolls a tall page first, then turns it), Home / End, swipes, taps from top to bottom as in the EPUB reader (upper third back, the rest forward; a zoomed page moves with the finger instead),
click the progress bar to jump, full screen, dark/light. The page number is saved per user like an EPUB's position, so comics
reopen where you stopped and appear under "Pick up where you left off" until finished.

**Which archive it is** is decided by what the file contains, not by its name (many `.cbr` files are renamed ZIPs). ZIP and
TAR are read with Python's own libraries. **RAR and 7z need `bsdtar`** (libarchive): the Docker image installs it
(`libarchive-tools`, about 2 MB); on Windows 10 and later the system `tar.exe` is bsdtar; on Linux install `libarchive-tools`
(Debian, Ubuntu) or `libarchive`. pluteus runs it with a 30-second limit and an output limit, writing one page to its output;
nothing is extracted to disk. Not supported: password-protected and multi-part archives, and the oldest RAR variants. In a
user's **upload folder only ZIP comics open** (a stranger's RAR or 7z file is never handed to a C library); they can still
be downloaded. The admin Status page tells you whether bsdtar was found.

The server never extracts anything: for a ZIP it reads the central directory once to list the pages (images only, natural
order, `__MACOSX`/dot files/`Thumbs.db` skipped; the list is cached in the SQLite cache), then serves one entry per
request from `GET /cbz/{root}/{path}?page=N` (0-based). Pages are cacheable (ETag) and bounded: at most 5000 pages and
80 MB per page, enforced while reading, so a zip header that lies cannot blow up memory. Measured on a real 184-page
graphic novel over SMB: about 0.1-0.2 s per page.

Not built: two-page spreads, right-to-left, webtoon scrolling, page resizing, ComicInfo.xml titles.

### OPDS page streaming (PSE) for Android comic apps

Each CBZ in an OPDS feed also carries an **OPDS-PSE v1.2** stream link, so apps that support it (Panels, Chunky,
KOReader and others) can read a comic page by page from the server instead of downloading the whole file first:

    <link rel="http://vaemendis.net/opds-pse/stream" type="image/png"
          href="/cbz/{root}/{path}.cbz?page={pageNumber}" pse:count="184" pse:lastRead="6" pse:lastReadDate="..."/>

`{pageNumber}` is 0-based (as the spec says) and the same endpoint the web reader uses; `pse:lastRead` is 1-based and
comes from the user's saved reading position, so an app can resume where the web reader stopped. The link `type` is
always one the spec allows (jpeg/png/gif, from the first page; clients decode by the real bytes, so WebP pages work).
Pages are served as stored: `{maxWidth}` is not used. A comic whose page list cannot be read simply gets no stream link
and stays downloadable. Built from the spec text and tested against it; **not yet tried in a real Android app**.

The first time a feed page lists its comics, each CBZ's page list is read once (a full page of 50 comics took about
2.2 s over SMB, 22 ms afterwards, because the lists are cached). Set `opds_pse = false` in `[server]` to turn it off.

## File viewers (show all files)

With `show_all_files = true` (the default) the web listing shows **every** file, and each one opens in a viewer chosen
by its type at `/view/{root}/{path}`. Set `show_all_files = false` to go back to a books-only server (only the types in
`extensions` are listed or served). **OPDS feeds always list books only**, whatever this is set to.

| Type | Viewer |
|---|---|
| EPUB, CBZ | the book readers (above) |
| images (jpg, png, gif, webp, avif, bmp, ico, svg) | fit to window / to width / actual size (the zoom button in the bar), taps from top to bottom as in the readers, the other images of the folder one key press away, next image preloaded |
| audio (mp3, m4a, **m4b**, aac, ogg, opus, wav, flac), video (mp4, m4v, webm, ogv, mov, mkv) | a music player with the **cover, title, artist, album, year, genre and track** read from the file's tags (a `cover.jpg` / `folder.jpg` in the folder is the fallback; an **MKV** gives its title, year, genre, comment, length and the `cover.jpg` attachment that videoredactor, mkvpropedit or ffmpeg write, read through the file's index so the clusters are never touched; a movie with a cover shows it before play, with a dimmed copy filling the bars beside it), a position bar and a **volume control** (a speaker that mutes and a short slider, on wide screens only: a phone has its own volume buttons; the level is remembered), both drawn by pluteus with a thin gold track and a round gold handle, **lyrics** (plain from the tag, or timed from a `.lrc` file with the same name, highlighted as it plays); folder listings stay plain file names (the tags are read only in the player). The same controls serve **movies**: the picture on top, the position bar as wide as the picture, a **full-screen** button (the whole player goes full screen, controls included), a click on the picture plays or pauses, a double click goes full screen, and **subtitles** from `.srt` or `.vtt` files with the same name next to the movie (`Movie.srt`, `Movie.en.srt`, `Movie.no.forced.vtt`; a **CC** button steps through the languages and off, and remembers the choice; subtitles stored inside the video file and `.ass`/`.sub` files are not read); without the script the browser's own controls remain. Big buttons: **rewind and fast-forward 30 s** (old-school double triangles), **-** and **+** for the speed on the outside, and the **speed** (0.5x to 3x, remembered in the browser) written along the top of the play button when it is not normal (tap the area above the button to switch between 1x, 1.25x, 1.5x and 2x). For **audiobooks (m4b)** there is also a **sleep timer** (15, 30, 60 minutes or the end of the file) and bookmarks. The speed controls can be hidden in Settings. The position is saved per user and resumes; Range requests work, so seeking in a 1 GB audiobook is instant. When a file ends (or Next / Previous is pressed) the next one in the folder plays **in the same player on the same page**, so one press carries a whole folder, also in browsers built on Android's WebView (TV Bro on a TV) that want a press for every new video; title, counter, subtitles, the address and the lock-screen information follow, and full screen stays on. A file the page cannot take over this way (a song, or one with lyrics, chapters or subtitles where the other has none) opens its own page as before. In such WebView browsers a movie without a cover gets a transparent poster, so no grey placeholder shows before it plays. Lock-screen / notification controls (title, folder as album, skip, next/previous) through the Media Session API. Tried with a real 11-hour `.m4b` in a desktop browser (play, skips, speed, resume); **not yet on a phone**: whether playback continues with the screen off is up to the browser. **Chapters** (the chapter list that audiobook tools write into an m4b; click to jump, the current one is marked) and **bookmarks** (audiobooks only; saved per user and file in the server's `state.sqlite3`, so they are in the daily state backups). Chapters also come from the ID3 CHAP frames of an mp3 |
| radio station files: `.m3u`, `.pls`, `.url` holding an `http(s)://` stream address | a **radio player**: the file `NRK P1.m3u` with the line `https://.../stream.mp3` (and optionally `#EXTINF:-1,NRK P1` above it for the name) opens a play button with the station name; a file with several stations shows them as a list, one tap switches. The browser plays the stream itself (mp3, aac and ogg streams work; **HLS** `.m3u8` manifests do not, except in Safari); pluteus only reads the file and never fetches the address. Play joins the live broadcast, stop drops the connection. A station on plain `http://` is blocked by the browser on an `https://` page (you get a message saying so); use an https address for those. Only this page gets a CSP that lets media come from other servers. **Building a station library:** Settings has **Find radio stations** and **Find TV channels** (for users with an upload folder). They search the public directories radio-browser.info and iptv-org from your browser, let you listen or try a channel, and save the ticked ones as one `.m3u` file each into your upload folder (`Radio/` or `IPTV/`, optionally a subfolder or a folder per country), where pluteus plays them. pluteus only writes the files; your browser talks to the directories. **Live channels (IPTV):** a station file whose address is an HLS stream (`.m3u8`) opens in a video page instead (hls.js is vendored for browsers that cannot play HLS themselves). It plays one channel per file, with no programme guide, and when you leave the channel page the sound carries on in the player bar (with a **Picture** link back; a switch in Settings turns that off); the stream's server must allow playback from a web page, and an `http://` channel is blocked on an `https://` site, in which case the page says so. Keep IPTV lists out of a top-level `Radio` folder. A playlist of local music files, or a file with no http address, stays a text file; "Show as text" always shows the file itself |
| PDF | pdf.js (vendored under `static/vendor/pdfjs`, nothing from a CDN) draws one page at a time; range requests show page 1 of a big file before it has downloaded; fit width/page, zoom, invert for night reading, page seek bar, swipe/tap/keys; the page is saved per user. Needs `blob:` in the CSP `style-src` (set) |
| Markdown (`.md`, `.markdown`) | rendered as a page: headings, lists, task lists, tables, code blocks, quotes, links; images and links to other files in the same library work. **Raw HTML in the file is shown as text, never run**; links may only go to http(s), mailto or the library; remote images are not loaded. A **Source** button shows the file as plain text. Files over 256 KB are shown as text instead. Rendered by the small `mistune` package |
| CSV / TSV (`.csv`, `.tsv`) | a table: separator guessed (comma, semicolon, tab, bar), sticky header row, zebra rows, numbers right-aligned, **click a header to sort** (numbers sort as numbers, also with decimal commas), a **filter box**, quoted cells with commas and line breaks handled. Shows at most 5000 rows and 100 columns (cut with a notice); anything that is not really a table falls back to text. **Source** shows the raw text |
| Word, OpenDocument text, RTF, PowerPoint (`.docx`, `.doc`, `.odt`, `.rtf`, `.pptx`, `.ppsx` and their template forms) | the words as a page, drawn like Markdown: headings, bold and italic, lists, tables; a presentation gives a heading per slide with its notes. An old `.doc` comes out as plain paragraphs. Pictures, layout, headers, footnotes and comments are left out. Read by pluteus itself (standard library only, no Office or LibreOffice needed); files over 64 MB, damaged or locked files get an info page instead |
| Excel, OpenDocument spreadsheets (`.xlsx`, `.xls`, `.ods` and their template forms) | the cell values as the CSV table above (sort, filter, the same limits), one sheet at a time with a **tab for each sheet** at the foot. Dates, times and percentages as the cell's format shows them, a formula's last value (not the formula); charts and formatting are left out. Empty rows above the first filled row are skipped, and that row is the header |
| ZIP (`.zip`) | lists what is inside (path, size, date) with **View** for text and image entries and **Download** for any entry; nothing is unpacked to disk. Entries are chosen by their number, never by name. See "Zip files" below |
| text, code, logs, json, xml, html source, ... | server-rendered, always HTML-escaped; encoding detected (UTF-8/16/32 with BOM, UTF-8, Windows-1252, Latin-1) and named in the footer; text size and wrap; shows the first `text_view_kb` KB (default 1024) with a clear notice and a download link |
| **anything else** | plainly-text files (a README, an unknown extension) open as text; binary files get an info page (type, size, date) with **Download** and **View as text**, which opens even binary data as text |

Progress (position, page, time) is kept for books, PDFs, audio and video and feeds the **"Pick up where you left off"** box on the home page (a type icon, the library and folder, the percentage). A small **x** on a row takes the file off that list: its saved position is kept, and it comes back by itself the next time it is opened. The list is per user.

### How files are served safely

Listing every file means serving files from the same web address as the login, so active content must never run there:

- `/dl` is **always an attachment** (never displayed), with `nosniff`, so an HTML or SVG file can only be saved.
- `/raw` is the only inline route, and only for images, audio, video and PDF, each with **the type pluteus states** (a file
  named `x.png` that contains HTML is still served as `image/png`). Nothing scriptable (html, xml, js, css, ...) is ever inline.
- SVG is only shown through an `<img>` tag (scripts never run there) and, if opened directly, carries
  `Content-Security-Policy: sandbox`.
- Text is rendered escaped inside a `<pre>`, so viewing an HTML file shows its source.
- **Zip files** (`/zip/{root}/{path}?i=N&as=dl|raw|text`): an entry is picked by its number in the archive, so an entry
  named `../../x` or `C:\x` can never become a path; downloads are always attachments named with a sanitised local name;
  only images are shown inline (30 MB at most, with the type pluteus states, SVG sandboxed); the text viewer reads at most
  `text_view_kb` KB of an entry however large it is (a zip bomb costs one limit's worth of work); an entry that claims
  or turns out to be larger than the limit is refused; encrypted entries are listed but never opened; very large listings
  show the first 2000 entries. Names are decoded as UTF-8 when the archive did not say.
- Hidden folders, the `.adult` marker, excludes and per-user roots apply to every route, exactly as before.
- With `show_all_files`, pluteus **refuses to start** if `data_dir`, `cache_dir`, `themes_dir` or the config file itself sit
  inside a library root (the sessions and password hashes would otherwise be listed and downloadable).

## Uploads (personal folders)

Set `uploads_dir` and every user gets a private folder, `uploads_dir/<user name>`, shown as the top-level folder **uploads**
(web and OPDS, so a book you upload can be opened in a reader app straight away). There you can **upload** (several
files, with a progress bar), **create folders**, **rename** and **delete** (a folder only when it is empty).

- It is a **staging area**: pluteus never writes into the libraries. You sort what arrives into them on disk.
- **Streamed, not buffered:** the upload goes straight to a hidden temp file in the user's folder (no memory, no system
  temp folder, so it also works with a read-only container), then takes its final name. A name that already exists gets
  ` (1)`, ` (2)`...; nothing is ever overwritten. A dropped connection leaves nothing behind.
- **Names are made safe for Windows:** folders in a name are stripped, `< > : " | ? *` and control characters become `_`,
  trailing dots/spaces and leading dots are removed (leading-dot names are hidden by pluteus), `CON`/`NUL`/`COM1`... get a
  `_` in front, and the length is capped with the extension kept.
- **Limits** (`upload_max_mb`, optional `upload_quota_mb`) are enforced while the bytes arrive, a refused file costs no disk
  and does not stop the other files in the same request. The disk is also kept 512 MB from full.
- **Separation:** nobody sees another user's folder; the anonymous user and users with `upload = false` have none;
  rename/delete only work inside your own folder; the config refuses an `uploads_dir` that overlaps a library, `data_dir`,
  `cache_dir`, `themes_dir` or the config file, and user names that cannot be folder names.
- **Android "Share to pluteus":** when uploads are on, the web manifest declares a share target. Install pluteus from the
  browser's menu ("Add to Home screen" / "Install app"), then Share from any app and pick pluteus; the files land in the top
  of your upload folder. This needs **HTTPS** (browsers only install web apps from secure addresses, so put pluteus behind
  Caddy or similar) and **did not install on the one phone it was tried on** (see Not yet). The server side is tested; browsers differ on what they send
  with a share (no `Origin`), so the share route accepts a request the browser itself started (`Sec-Fetch-Site: none`).
- Needs the small `python-multipart` package (installed with pluteus).
- **Caddy snippet, pluteus settings and the step-by-step phone test:** [docs/https-and-phone-test.md](docs/https-and-phone-test.md).

| URL | What |
|---|---|
| `POST /upload/uploads[/{folder}]` | multipart upload into a folder of your upload area (`Accept: application/json` answers JSON) |
| `POST /files/{mkdir,rename,delete}/uploads/{path}` | new folder (in `path`), rename (`name` field), delete |
| `POST /share` | the Android share target |
| `GET /manifest.webmanifest` | web app manifest (adds `share_target` when uploads are on) |

## Radio and IPTV folders

A folder made of station files (`.m3u`, `.pls`, `.url`), or of folders that are (a country folder per country, say), is shown as
stations, not as files:

- **One flat grid of logo tiles.** Every station below the folder is in the grid, whatever sub-folder it sits in. Radio logos are square,
  channel logos are 16:9, and a station with no logo gets a radio or TV symbol. The List and Covers switch is not shown there.
- **Find and filter.** A search box, one chip per country folder, and a **Random** button that opens one of the stations showing.
  Tapping a tile opens the player.
- **Other files.** Files in the folder that are not stations are not in the grid; the line under the title says "Show N other files
  too" and opens the ordinary folder, which is also where you rename or delete files (`?plain=1`).
- **Only real station folders.** A folder with a few station files among many other files stays an ordinary folder (stations must be
  at least half of its files).
- **Live card.** On the home page the saved `Radio` and `IPTV` folders of your upload folder have their own **Live** card, above
  Browse, with a radio or TV icon and the number of stations or channels.
- **Set a logo by hand.** In your own upload folder the grid has an **Edit logos** switch. While it is on every tile shows a camera
  button (and the stations do not play): pick a PNG, JPEG or WebP and it is checked, made no larger than 512 pixels and saved
  beside the station file as `Name.png` or `Name.jpg`, replacing a picture of another type that was there. A logo can also be put there
  by hand under the same name, or fetched for the saved stations with the pickers' "Fetch missing logos" in Settings.

## License

MIT, see [LICENSE](LICENSE). The bundled third-party scripts keep their own licences: epub.js (BSD-2-Clause), JSZip (MIT), pdf.js (Apache-2.0)
and its fonts and WebAssembly decoders; the licence texts sit next to the files in `pluteus/static/vendor/`.
