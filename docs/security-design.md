# How Pluteus protects the server

This page is for developers, and for people who check the security of Pluteus. It describes how each part is protected and where the code is. The page for
users is [SECURITY.md](../SECURITY.md).

## App keys

An app key (admin page, Users, **Make a key**) is stored in clear text in `state.sqlite3` and in its daily copies in `backups/`. The salted-token
logins of Subsonic apps and KOReader cannot be checked against a hash.

- A login with the key cannot change the library, upload, edit notes, change settings or reach the admin page.
- In a music app or KOReader it does store that app's own state for its user (stars, the play queue, a reading position). It may open the radio relay.
- The key is never shown again after it is made and never written to the log. It can be revoked at once.
- It is checked before the wrong-password lock and never lifts one. A lock on a name stops strangers guessing its password, not the user's own apps.

Protect `data_dir` like a password file.

## Server users and their keys (linked libraries)

Only the SHA-256 of a server user's key and its first eight characters are stored, so `state.sqlite3` and its copies hold nothing that can be used as a key.

- A server user (`[[server_users]]`) is not a user: it has no password and never appears in `users`. Its key is not accepted as a login on the site,
  WebDAV, the admin page or in a `/k/` address.
- The key opens `/link/v1` and nothing else, sent as `Authorization: Bearer ...`. That address answers to no other login.
- It only reads, and only the libraries named for that server user in `config.toml`. It never reads an upload folder, notes or the admin page.
- It gets `.adult` folders only with `adult = true`, and they are then marked as adult in what it is sent. It gets video only with `video = true`.
- `.private` folders stay closed unless the file names the server user.
- A key made again or revoked on the admin page, or a server user taken out of the file, stops working at once.
- The admin page's Users tab can add and remove a server user. It edits the entry in `config.toml` and keeps the comments.
- Removing a server user also deletes its key and any invite not yet used. The rights of an existing server user are changed in the file. The one exception is the
  `trusted` mark below, which the Users tab can change.

### A trusted link: one of your own servers says who is reading

By default every user of the other server reads here as the one server user, the guest. A link between servers you run yourself can be marked on both sides, and then
each reader keeps their own rights. Neither side alone does anything.

- **Here, on the server that shares:** `trusted = true` on the server user ("One of my own servers: it may say who is reading"). It is set when the server user is added,
  or from the row on the Users tab later, and is in force at once.
- **There, on the server that reads:** the tick "One of my own servers: tell it who is reading" on the linked server's row. It is kept in `state.sqlite3` (table `linkedtrust`)
  and goes with the link. Linking again under the same name (a new invite) starts with it off, because it was given for the server that was there before.
- The name goes in a header, `X-Pluteus-Reader`, percent-encoded. It is read only after the link key has been accepted, and only on a link marked `trusted`.
- The name must be a user of this server **right now**, exactly (letter case counts; nothing is loosened as at the login). A user taken out of the file stops at once.
  A name that is not a user is refused (403, `no-user`), never answered as the guest. A name sent on a link that is not marked is refused too (403, `not-trusted`).
  The reading server says both in words ("Home has no user named bob").
- A request without a name is the guest, as before. Someone who signed in nowhere (`anonymous_user`) is never named, so they read as the guest.
- The request is answered as that user, **limited by the link as well**: only the libraries both allow, the adult right only when both have it. Video stays the link's own switch.
- An administrator reads as an ordinary user. A `.private` folder that names nobody stays closed through a link, and one that names the reader opens for them.
- The key reads, and writes **one thing only**: the named reader's place in a book (`PUT /link/v1/progress/...`). Naming a user adds no way to upload, change a file,
  a setting or a user, or open the admin page.
  - It is refused (403, `no-reader`) when the call names nobody, and (as above) when the link is not trusted or the name is no user here. A guest link writes nothing.
  - It is allowed only for a book that reader may open here: the same check as the site's own place (`lib.file_info`), with the reader's rights cut down by the link. A book
    in an adult folder, in a library the link or the reader does not have, in a `.private` folder that does not name the reader, or a video the link does not carry gives 404.
  - It is stored under that reader's name, in one step: a place is kept only when this server has none that is as new (the one saved last wins), a time in the future counts
    as now, and a finished book leaves the reader's "Read next" list. The locator is text of up to 2048 characters and the percent a number; a larger body is refused.
  - On the reading server a place goes over only for a link marked on this side too. It is saved there first, so a server that is down costs nothing. A place the other server
    did not take is sent again every 30 seconds by one small thread, until it is taken. A refusal that another try would not change (no such user, book or key) is not tried again.
    A place saved before the link was trusted goes over when its book is next opened, and only if it is newer than the other server's; the thread never sends those.
    Switching the tick off deletes nothing over there.
  - A place that comes back from the other server is checked like all else (text up to 2048 characters, a number from 0 to 1, a time cut to now) before it is kept.
  - The two servers' clocks decide which place is newer: keep them right (a time server), or an older place can win when two readings are minutes apart.
- **Copying the users (cards 97 and 101A-105A).** `GET /link/v1/users` hands over each user's name, **password hash**, libraries, adult, upload and notes: never admin, and never
  `anonymous_user`. It answers only a trusted link, and only while an administrator of the sharing server has opened a copy for that server user by hand (a button on its row,
  ten minutes, kept in the table `linkcopy`). A closed copy answers 403 `no-copy`, an unmarked link 403 `not-trusted`. The window ends by itself, and revoking the key or removing the
  server user closes it. The hashes are what a thief with a key would most want (guess the password offline, then sign in, an administrator too), so the window is off unless you
  open it, and a server you do not run yourself should never get one. On the reading server an import needs the same tick on its side, is started by an administrator, and fetches
  the users twice: once to show them (no hash reaches the page) and again on saving, so nothing secret passes through the browser. Every row from the other server is checked
  (a name without a colon, printable and not longer than 200 characters; a hash in scrypt form with limits on its cost; libraries as text; rights as true or false); a row that
  fails is left out and counted. A name that is already a user here (letter case ignored) is never changed. An imported user is not an administrator, and has no app key.
- If the key leaks, the thief can name any user of the sharing server and read what that user may read there, within what the link allows, until the key is revoked.
  It can also write that user's place in any book the user may open there (and so spoil a place, but change nothing else). While a copy is open (ten minutes), it can also
  read every user's password hash.
  The sharing server cannot tell the difference, so give a trusted link only the libraries and adult right you would give that guest anyway.
- The same name on both servers is the same reader (card 97), and the reading server alone decides who carries a name. Whoever administers the reading server can add a user
  with any name and read as that user here, within the link's limits. Mark only a server whose administrators you trust as you trust this one's.

### Invites

An invite is the only way a server user's key is made, and nobody sees or copies the key.

- **Make an invite** on the admin page's Users tab shows a code of 192 random bits once. It works once, for ten minutes.
- Only its SHA-256 is kept. A newer invite for the same server user replaces it.
- The other server swaps it at `POST /link/v1/accept`, the one address under `/link/v1` that needs no key.
- That address compares every pending code in constant time. It answers a wrong, used or expired code the same way (403).
- It turns an address away after five wrong codes in five minutes (429, counted apart from logins).
- It takes the code in the body, so no access log has it. The key it makes replaces any earlier key of that server user.
- Whoever holds an invite within its ten minutes can link as that server user, so give it only to the other server's administrator.

On the receiving side the key is kept sealed with the vault and is never shown. The vault's key is `relay_key`, or `relay.key` in the data folder. That file is made the
first time a server is linked: keep it with your backups.

A call to a linked server uses a private address (a home network, Tailscale) as it is. A public address is used only over https with its certificate checked. A redirect
is never followed.

### Showing a linked server's folders

- A linked server shows only to the users ticked for it (or Everyone) on the admin Users tab. Anyone else gets "not found", also by direct address. Nobody is ticked at first.
- Everyone who sees it reads as one guest of the other server, unless the link is a trusted one (above). So the 18+ rule is kept here too: a user without the adult right gets no entry and no folder the other server marks `adult`, and a file is passed through only when its folder is not marked.
- The other server's answers are not trusted. File names, book details and page counts are checked on the way in. A download is passed through with only a few of its headers taken, in a fixed form. Its type is always `application/octet-stream`, the file name is made here, and `X-Content-Type-Options: nosniff` is added. A cover or a comic page keeps its type only if it is a plain picture type.
- A linked server that hangs cannot stop this one: at most six calls for readers go to one server at a time, the rest wait without holding a thread. A small answer has 30 seconds in
  all, and a file that comes slower than 1 KB a second is given up.
- A folder counts as adult by its real place as well: a link (junction, symbolic link) into an adult folder is marked in the listing, and a file reached that way carries
  the header `X-Pluteus-Adult`, which the reading server obeys.
- Of the browser's request headers only `Range`, `If-Range` and `If-None-Match` go on. The key goes only to the address the administrator linked.
- The place in a linked book is kept here, per user, and is sent to the other server only on a trusted link (above). A place can be saved only for a book the user opened. The adult mark of the book's folder is stored with it, because the home page asks no other server: a user without the adult right, or no longer ticked, does not see the book on the home page and cannot read or write its place. If the other server marks a folder later, the title leaves the home page when the user next tries to open the book.

## The shared anonymous login

`anonymous_user` is one user for everyone without a login. Reading positions, shelves and bookmarks made through it are shared by all who use it. Its settings
cannot be changed through the site, and it cannot keep playlists.

## Files and paths

- Path segments are validated: no `..`, no `/`, and on Windows no `\` or `:`.
- The real path (symlinks, junctions) must stay inside the root.
- With `show_all_files = false`, only the configured file extensions are served.
- Hidden and excluded items cannot be told from missing ones.

## How files are served safely

Listing every file means serving files from the same web address as the login, so active content must never run there:

- `/dl` is **always an attachment** (never displayed), with `nosniff`, so an HTML or SVG file can only be saved.
- `/raw` is the only inline route, and only for images, audio, video and PDF, each with **the type Pluteus states**. A file named `x.png` that contains HTML is
  still served as `image/png`. Nothing scriptable (html, xml, js, css, ...) is ever inline.
- SVG is only shown through an `<img>` tag, where scripts never run. Opened directly, it carries `Content-Security-Policy: sandbox`.
- Text is rendered escaped inside a `<pre>`, so viewing an HTML file shows its source.
- The book's page in the EPUB reader is sandboxed, so scripts in a book never run.
- Raw HTML in Markdown is shown as text. Links may only go to http(s), mailto or the library, and remote images are not loaded.
- Hidden folders, the `.adult` marker, excludes and per-user roots apply to every route.
- With `show_all_files`, Pluteus **refuses to start** if `data_dir`, `cache_dir`, `themes_dir` or the config file sit inside a library root. The sessions and password
  hashes would otherwise be listed and downloadable.

**Zip files** (`/zip/{root}/{path}?i=N&as=dl|raw|text`):

- An entry is picked by its number in the archive, so an entry named `../../x` or `C:\x` can never become a path.
- Downloads are always attachments, named with a sanitised local name.
- Only images are shown inline: 30 MB at most, with the type Pluteus states, and SVG sandboxed.
- The text viewer reads at most `text_view_kb` KB of an entry however large it is, so a zip bomb costs one limit's worth of work.
- Office files are read with limits on the unpacked size and on the number of XML elements, records and table cells, shared by all sheets or slides of a file. At most two
  are read at a time.
- An entry that claims or turns out to be larger than the limit is refused. Encrypted entries are listed but never opened.
- Very large listings show the first 2000 entries. Names are decoded as UTF-8 when the archive did not say.

**Comics:** the server never extracts anything to disk. It runs `bsdtar` for RAR and 7z with a 30-second limit and an output limit, and one page goes to its output. A page
is at most 80 MB, enforced while reading, so a zip header that lies cannot fill the memory. In a user's upload folder only ZIP comics open: a stranger's RAR or 7z file is never
handed to a C library.

## Station logos (server-side fetch)

When the radio or TV picker saves a station, the server downloads its logo once. The address comes from a request, so it is treated as hostile
(`pluteus/fetchimage.py`):

- Only plain `http` and `https` on ports 80 and 443, with no user name or password in the address.
- Every address the name resolves to must be public. Private, loopback, link-local, multicast and reserved addresses are refused.
- The connection goes to the checked address itself, so a name cannot answer differently the second time.
- At most three redirects, with each one checked again.
- At most 1.5 MB is read, in at most 10 seconds in all. The name look-up, the connection and the headers count too.
- The downloaded bytes are never kept. They must open as a PNG, JPEG, GIF or WebP picture (SVG is not taken).
- A fresh PNG or JPEG of at most 256 pixels is written beside the station file.

A logo that fails costs only that logo. The same guard is meant for any later feature that fetches an address on the server's behalf.

## `relay_allow`: trusted hosts on a private address

The relay, the logo fetch and the playlist fetch only connect to public addresses: an address from a request must never reach your own network. `relay_allow` is the
exception that an administrator makes.

- Each entry is an exact `"host:port"` string in the config (`192.168.1.99:9191`): no wildcards, no paths, no names that merely resemble it.
- A listed host may be on a private address, and on that port only. Another port on the same host, or another host, keeps every rule.
- It applies to everything the server fetches for a user. List only machines whose streams and playlists your users may reach through Pluteus.

## An app key in the OPDS address (`/k/<key>/opds`)

This is for reader apps that never send the login they are given. The key is the app key of a user: 144 random bits, so it cannot be guessed. A wrong one is sent on
as a wrong password, and is counted by the same limits.

`pluteus/keypath.py` takes `/k/<key>` off the path and gives the request the Basic login the key stands for. The rest of the server is unchanged:

- The user stays read-only: no uploads, no changes, no admin page.
- Only the paths a feed links to answer: `/opds`, downloads, covers, thumbnails and comic pages.
- The web pages, uploads, the admin page, Subsonic, WebDAV and every write are refused through a key address.
- Links in feeds answered this way carry the key, so the app can follow them.

**The trade-off:** the key is a secret in an address. It ends up in the app's catalogue list and in the logs of anything in front of Pluteus: a proxy such as Caddy logs
the whole address. Pluteus masks it in its own access and debug logs. Treat the address like a password. Revoking the app key ends every address that holds it.

## Debug logging (`debug = true`, or the admin page for 15 minutes)

Off by default. While on, each request to the site leaves one line in the log and in a short list in memory (`pluteus/debuglog.py`). The line holds:

- the method, the path, the *names* of query parameters and the status;
- the client address, what the proxy said (`X-Forwarded-*`), User-Agent and Accept, and the names of the cookies;
- for a login its kind, how long the name and password are, whether the name matches a user, and why it was refused.

**Never recorded:** passwords, keys and tokens, cookie values, query values, request bodies, file contents. It writes no file of its own, and a restart forgets the lines
in memory. The server's own log can still be a file, for example with the tray program.

`debug = true` keeps it on for as long as the server runs: a config line is a deliberate choice. The admin switch ends by itself after 15 minutes. The admin page can
download a diagnostics text with the version, a summary of the settings (names and switches, no paths, keys or addresses) and the lines. It is on the admin page only.

## Notes written from the browser

Libraries are read-only by design. A note edited or added on a folder page is a *personal copy* in the user's own upload folder
(`Notes/<library>/<folder>/artist.md`), written by `pluteus/notes.py`:

- Only the recognised note names are accepted for a library folder: `artist.md`, `author.md`, `series.md`, `album.md`, `about.md`, `readme.md`.
- The folder must exist and be one the user may see. Nothing outside the upload folder is touched.
- The text is at most 64 KB, has no NUL bytes, and counts against the space limit.
- The write is atomic: a temporary hidden file, then a rename. A save that finds the file changed since the page was opened is refused.
- The editor is a normal same-site POST with the usual cross-site checks. It is never available to the shared anonymous login or to an app key.
- A note in the user's own upload folder is edited in place under the same limits (`.md`, `.markdown`, `.txt`).

The only way Pluteus writes into a library is the opt-in **shared note**. It needs a root with `notes = "edit"` in the config *and* a user with `notes = true` (a column
on the admin Users page).

- It writes the same recognised note names, into a folder inside that root which the user may see, with the same atomic write and changed-file check.
- It can also remove such a note. No older copy is kept.
- It refuses a symbolic link, or a folder where a note file should be.
- An existing note in another letter case is the file that is written, so there are never two.
- A library mounted read-only (the example compose file) cannot take it.

Notes are Markdown rendered by the same safe renderer as any `.md` page. `artist.nfo`, `album.nfo` and `metadata.opf` are read only for their text, at most 256 KB. The
standard XML parser reads them after a check that refuses any document declaring entities.

## The stream relay (`relay = true`, off by default)

With the relay on, the server fetches a radio station or an HLS TV channel for a browser that cannot play it directly (plain http on an https site, a server that refuses
web pages). The code is in `pluteus/relay.py`. It shares its address guard with the logo fetch (`pluteus/fetchimage.py`).

- **Who:** only signed-in users with an upload folder; never the shared anonymous user.
- **Which addresses:** only an address that a station file the user can open holds. The page names the file and the number of the station (`/relay/<library>/<file>?i=N`). A
  request cannot carry an address, and an address in the query string is ignored.
- **HLS:** the server rewrites the playlist and replaces every address in it (variant playlists, segments, keys, maps) with a **signed token**. The token is an HMAC with a key made at
  start-up. It names that address for that user only and lapses after an hour, so a client can fetch only what the server offered it.
- **How an address is checked:** as for the station logos: http or https, no login in the address, public addresses only, a connection to the checked address, and at most three
  redirects with each one checked again.
- **What comes back:** the type of a piece is decided by what it contains. A radio stream keeps the source's own type only when that is an audio type (sent with `nosniff`). Nothing
  else of the source's headers is passed on.
- **Time limits:** a playlist or a piece is fetched within a time limit for the whole fetch (10 or 30 seconds), and one user has at most two such fetches running.
- **Refusals:** a reply that is not audio (for radio), or not a playlist where one is expected, is refused with a reason.
- **Open streams:** a stream that stalls for 15 seconds is ended. At most `relay_streams_user` (default 2) and `relay_streams_total` (default 6) streams are open at once.
- **Leases:** an HLS channel holds a lease that every playlist refresh renews and that lapses when the player leaves. A failed playlist does not keep its place.
- **Sizes:** pieces are capped at 30 MB and playlists at 1 MB, with at most eight pieces per user at once.
- **Now playing:** a short side connection reads one ICY metadata block (about 16 KB). Answers are kept for ten seconds, and at most four look-ups run at once.
- **Bandwidth:** traffic through the relay uses the server's upload bandwidth, which is why it is off by default and limited.

### Stored logins and headers for protected streams (`pluteus/vault.py`)

A user stores an entry under Settings, My streams: a name, a login or token, headers (`Referer`, `User-Agent` ...) and the host names they may be sent to. A station file refers
to it with `pluteus-stream="Name"` on its `#EXTINF` line. That station then always plays through the server.

- **Encrypted at rest:** every entry is a blob in the state database, sealed with keys derived (HMAC-SHA256) from one master key. The data is XOR-ed with an HMAC-SHA256 keystream in
  counter mode, with a fresh random nonce each time.
- **Checked first:** an HMAC-SHA256 tag over nonce and ciphertext is verified in constant time before anything is decrypted. A wrong key or a changed blob is refused, never decrypted to
  garbage. The database holds no login, header or host in clear. It is built only from the Python standard library.
- **The key:** `relay_key` in the config wins (stretched with PBKDF2). Otherwise it is a random key in `relay.key` in the data folder. With no data folder, it is a key for this run only.
- **The key file** is created with owner-only permissions where the system supports it. It is never replaced if it exists but is unusable.
- **A changed key** is reported ("stored with another key"), because each entry carries the fingerprint of the key it was sealed with. **Back up the data folder or keep the config key:**
  entries cannot be recovered without the key.
- **Only the user who stored it:** an entry is looked up by the signed-in user's name and its name. Another user, and the administrator, cannot use or read it. The entries of a removed
  user are deleted.
- **On the admin page** the relay box shows only counts of stored streams per user and the key's fingerprint, never a name or a value.
- **Sent only where it belongs:** the login and headers go only to the host names the entry lists. This is decided again at every hop, so a redirect or a playlist piece on another host
  never carries them (like `curl`).
- **Never shown:** playlist tokens carry the entry's name, never a secret. Nothing of an entry appears in a page, a log or an error message.
- **Headers** that could break the request (`Host`, `Content-Length`, `Authorization` ...) cannot be set.
- **The limit of this:** the key has to be readable by the server. Someone who can read both the data folder and the config, or the running process, can open the entries. The encryption
  protects a copy of the database, a backup or a leaked state file, not a compromised server.

## Casting to TVs and Chromecasts (`cast = true`, off by default)

Casting adds media addresses and a small API. The code is `pluteus/cast.py` (tokens), `pluteus/castdevices.py` (the devices) and the routes in `pluteus/app.py`. Pluteus connects only
to the devices listed in `[[cast_devices]]` by address; no request can name a device address.

- **Media addresses** (`/cast/<token>/<name>`): a TV or Chromecast cannot log in, so the address carries its own credential. The token is signed (HMAC-SHA256) and names **one file for
  one user**, for twelve hours. Whoever holds the address can read that one file until it lapses.
- **The signing key** is `cast.key` in the data folder, with owner-only permissions where the system supports it. It is never replaced if it exists but is unusable.
- **Rights** are looked up again at every request, as they are **now**: a removed user, a folder closed since, or a deleted file ends it at once.
- **Logs:** the token is masked in the access and debug logs (`/cast/***/`). A reverse proxy in front of Pluteus may still log it.
- **CORS:** the route answers with `*` because a receiver asks for it. The token, not the origin, protects the file. Only music and video types a device plays are offered.
- **The address a device is told to fetch from** is `cast_media_base` from the config, else the address the user opened the page with (behind `trust_proxy`, the forwarded host). It is
  checked to be a plain host and port, and `localhost` is refused.
- **A made-up `Host` header** from a signed-in user can therefore point a device at another host. The token in it is only for a file that user can already read.
- **Who may cast:** every signed-in user, never the shared anonymous user (`anonymous_user`), narrowed per device with `users = [...]`. Starting or controlling playback needs the same
  login and the same cross-site check as any other write. An app key (read-only) cannot start anything.
- **What a device reports** is shown only to users who may cast to it. Errors from a device are shown as a short sentence, capped in length.
- **Limits:** requests are capped at 16 KB. A device that does not answer is retried every 30 seconds in a background thread, and never holds up the server or a page.
- **The network side:** the devices must be reachable from the server and the server from the devices, so this is for a trusted home network. A device on the network can use a media
  address it is given. Do not publish the Cast port or the media route to the internet separately from the rest of the site.
