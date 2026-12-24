# Security

Pluteus is meant to run on a home server and, behind HTTPS, to be reachable from the internet, so security reports are welcome.

**Report a problem privately** with GitHub's *Report a vulnerability* button on the repository's Security tab, not as a public issue.
Please include the version (shown in the footer and on the admin Status page), how you run it (Docker or native, behind which proxy)
and the steps to reproduce.

Only the **latest release** gets fixes. When a fix is released, a published GitHub security advisory names the affected versions; an
installation with `update_check = true` then shows a red notice on the admin Status page.

**Known trade-off:** an app key (admin page, Users, Make a key) is stored in clear text in `state.sqlite3` and in its daily copies in
`backups/`, because the salted-token logins of Subsonic apps and KOReader cannot be checked against a hash. A login with the key cannot change the library, upload, edit notes, change settings or reach the admin
page. In a music app or KOReader it does store that app's own state for its user (stars, the play queue, a reading position) and may open the
radio relay. The key is never shown again after it is made and never written to the log, and can be revoked at once. It is checked before the
wrong-password lock and never lifts one: a lock on a name stops strangers guessing its password, not the owner's own apps. Keep `data_dir`
protected like a password file.

**A server user's key** (linked libraries, in progress) is different: only its SHA-256 and its first eight characters are stored, so `state.sqlite3`
and its copies hold nothing that can be used as a key. A server user (`[[server_users]]`) is not a user: it has no password, never appears in
`users`, and its key is not accepted as a login on the site, WebDAV, the admin page or in a `/k/` address. The key opens `/link/v1` and
nothing else, sent as `Authorization: Bearer ...`; that address answers to no other login. It only reads: libraries named for that server user
in `config.toml`, never an upload folder, notes or the admin page; `.adult` folders only when it has `adult = true` (and then marked as adult in
what it is sent), `.private` folders stay closed unless the file names the server user, and video only with `video = true`. A key made again or revoked on the admin page, or
a server user taken out of the file, stops working at once. The admin page's Users tab can add and remove a server user (it edits the entry in `config.toml`, comments
kept); removing one also deletes its key and any invite not yet used. Changing the rights of an existing server user is done in the file.

**An invite** is the only way a server user's key is made, and nobody sees or copies the key. "Make an invite" on the admin page's Users tab shows a code once
(192 random bits; works once, for ten minutes; only its SHA-256 is kept; a newer invite for the same server user replaces it). The other server swaps it at
`POST /link/v1/accept`, the one address under `/link/v1` that needs no key: it compares every pending code in constant time, answers a wrong, used or expired code
the same way (403), turns an address away after five wrong ones in five minutes (429, counted apart from logins), takes the code in the body so no access log
has it, and makes the key, which replaces any earlier key of that server user. Whoever holds an invite within its ten minutes can link as that server user, so
give it only to the other server's administrator. On the receiving side the key is kept sealed with the vault (`relay_key`, or `relay.key` in the data folder,
made the first time a server is linked: keep it with your backups) and is never shown. A call to a linked server uses a private address (a home network,
Tailscale) as it is, a public address only over https with its certificate checked, and never follows a redirect.

**The shared anonymous login** (`anonymous_user`) is one user for everyone without a login: reading positions, shelves and bookmarks made
through it are shared by all who use it. Its settings cannot be changed through the site.

What pluteus is built to hold up against, and what it is not, is described in the README (sections on running it on the internet and on
the admin page). The admin page is for the local network only: never route or forward its port to the internet.

## Station logos (server-side fetch)

When the radio or TV picker saves a station, the server downloads its logo once. The address comes from a request, so it is treated as hostile
(`pluteus/fetchimage.py`): only plain `http` and `https` on ports 80 and 443, no user name or password in the address, every address the name
resolves to must be public (private, loopback, link-local, multicast and reserved addresses are refused) and the connection goes to the checked
address itself (a name cannot answer differently the second time), at most three redirects with each one checked again, at most 1.5 MB read in at
most 10 seconds in all (the name look-up, the connection and the headers count too), and the downloaded bytes are never kept: they must open as a PNG, JPEG, GIF or WebP picture and a fresh PNG or JPEG of at most
256 pixels is written beside the station file (SVG is not taken). A logo that fails costs only that logo. The same guard is meant for any later
feature that fetches an address on the server's behalf.

## `relay_allow`: trusted hosts on a private address

The relay, the logo fetch and the playlist fetch only connect to public addresses (an address from a request must never reach your own network). `relay_allow` is the
owner's exception: each entry is an exact `"host:port"` string in the config (`192.168.1.99:9191`), no wildcards, no paths, no names that merely resemble it. A listed
host may be on a private address and on that port only (another port on the same host, or another host, keeps every rule). It applies to everything the server fetches
for a user, so list only machines whose streams and playlists you are happy for your users to reach through pluteus.

## An app key in the OPDS address (`/k/<key>/opds`)

For reader apps that never send the login they are given. The key is the music-app key of a user (admin page, Users), 144 random bits, so it cannot be guessed;
a wrong one is sent on as a wrong password (counted by the same limits, locked for strangers like any other). `pluteus/keypath.py` takes `/k/<key>` off the
path and gives the request the Basic login the key stands for, so the rest of the server is unchanged: the user stays read-only (no uploads, no changes, no admin),
and only the paths a feed links to answer (`/opds`, downloads, covers, thumbnails, comic pages): the web pages, uploads, the admin page, Subsonic, WebDAV and every
write are refused through a key address. Links in feeds answered this way carry the key so the app can follow them. **The trade-off:** the key is a secret in an
address: it ends up in the app's catalogue list and in the logs of anything in front of pluteus (a proxy such as Caddy logs the whole address). pluteus masks it in
its own access and debug logs. Treat the address like a password; revoking the app key ends every address that holds it.

## Debug logging (`debug = true`, or the admin page for 15 minutes)

Off by default. While on, each request to the site leaves one line in the log and in a short list in memory (`pluteus/debuglog.py`): method, path,
the *names* of query parameters, status, client address, what the proxy said (`X-Forwarded-*`), User-Agent and Accept, the names of the cookies, and
for a login its kind and what can be said without the secret (how long the name and password are, whether the name matches a user, why it was
refused). **Never recorded:** passwords, keys and tokens, cookie values, query values, request bodies, file contents. Nothing is written to disk by
it, and a restart forgets the lines. `debug = true` keeps it on for as long as the server runs (the owner asked for that: a config line is a
deliberate choice); the admin switch ends by itself after 15 minutes. The admin page can download a diagnostics text with the version, a summary of
the settings (names and switches, no paths, keys or addresses) and the lines. It is on the admin page only (local network).

## Notes written from the browser

Libraries are read-only by design, so a note edited or added on a folder page is a *personal copy* in the user's own upload folder
(`Notes/<library>/<folder>/artist.md`), written by `pluteus/notes.py`: only the recognised note names (`artist.md`, `author.md`, `series.md`,
`album.md`, `about.md`, `readme.md`) are accepted for a library folder, the folder must exist and be one the user may see, nothing outside the
upload folder is touched, the text is at most 64 KB and has no NUL bytes, it counts against the space limit, the write is atomic (temporary hidden
file, then rename), and a save that finds the file changed since the page was opened is refused instead of overwriting. The editor is a normal
same-site POST (the usual cross-site checks), and never available to the shared anonymous login or to an app key. A note in the user's own
upload folder is edited in place under the same limits (`.md`, `.markdown`, `.txt`).

The only way pluteus writes into a library is the opt-in **shared note**: a root with `notes = "edit"` in the config *and* a user with `notes = true`
(a column on the admin Users page). It writes the same recognised note names, into a folder inside that root which the user may see, atomically, with the
same changed-file check; it refuses a symbolic link or a folder where a note file should be, and an existing note in another letter case is the file
that is written (never two). A library mounted read-only (the Docker default) simply cannot take it. Notes are Markdown rendered by the same safe
renderer as any `.md` page; `artist.nfo`, `album.nfo` and `metadata.opf` are read only for their text, with the standard XML parser after a check that
refuses any document declaring entities, and at most 256 KB.

## The stream relay (`relay = true`, off by default)

With the relay on, the server fetches a radio station or an HLS TV channel for a browser that cannot play it directly (plain http on an https
site, a server that refuses web pages). It is the one place where the server connects to an address on a request's behalf, so it is built
around that: the code is in `pluteus/relay.py` and shares its address guard with the logo fetch (`pluteus/fetchimage.py`).

- **Who:** only signed-in users with an upload folder; never the shared anonymous user.
- **Which addresses:** only an address a station file the user can open holds. The page names the file and the number of the station
  (`/relay/<library>/<file>?i=N`); a request cannot carry an address, and an address in the query string is ignored. For HLS the server
  rewrites the playlist itself and replaces every address in it (variant playlists, segments, keys, maps) with a **signed token** (HMAC with a
  key made at start-up) that names that address for that user only and lapses after an hour. A client can fetch only what the server offered it.
- **How an address is checked:** plain http or https only, no user name or password in it, every address the name resolves to must be public
  (loopback, private, link-local, multicast and reserved addresses are refused), the connection goes to the checked address itself (a name
  cannot answer differently a second time), at most three redirects with each one checked again.
- **What comes back:** the type of a piece is decided by what it contains. A radio stream keeps the source's own type only when that is an
  audio type (sent with `nosniff`); nothing else of the source's headers is passed on. A playlist or a piece is fetched within a time limit
  for the whole fetch (10 or 30 seconds), and one user has at most two such fetches running. A reply that is not audio (for radio) or not a playlist where one is expected is refused with a reason.
- **Limits:** a stream that stalls for 15 seconds is ended; at most `relay_streams_user` (default 2) and `relay_streams_total` (default 6)
  streams are open at once (an HLS channel holds a lease that every playlist refresh renews and that lapses when the player leaves; a failed
  playlist does not keep its place); pieces are capped at 30 MB, playlists at 1 MB, and at most eight pieces per user at once.
- **Now playing:** a short side connection reads one ICY metadata block (about 16 KB); answers are kept for ten seconds and at most four
  look-ups run at once.
- **Stored logins and headers for protected streams (`pluteus/vault.py`):** a user stores an entry under Settings, My streams: a name, a login
  or token, headers (`Referer`, `User-Agent` ...) and the host names they may be sent to. A station file refers to it with
  `pluteus-stream="Name"` on its `#EXTINF` line, and that station then always plays through the server.
  - **Encrypted at rest:** every entry is a blob in the state database, sealed with keys derived (HMAC-SHA256) from one master key: the data is
    XOR-ed with an HMAC-SHA256 keystream in counter mode (a fresh random nonce each time) and an HMAC-SHA256 tag over nonce and ciphertext is
    verified in constant time before anything is decrypted. Built only from the Python standard library, no extra dependency. A wrong key or a
    changed blob is refused, never decrypted to garbage. The database holds no login, header or host in clear.
  - **The key:** `relay_key` in the config wins (stretched with PBKDF2); otherwise a random key in `relay.key` in the data folder (created with
    owner-only permissions where the system supports it, never replaced if it exists but is unusable); with no data folder, a key for this run
    only. Each entry carries the fingerprint of the key it was sealed with, so a changed key is reported ("stored with another key") and never
    breaks playback silently. **Back up the data folder or keep the config key:** entries cannot be recovered without the key.
  - **Only the owner:** an entry is looked up by the signed-in user's name and its name; another user, and the administrator, cannot use or read
    it, and the entries of a removed user are deleted.
    The admin page's relay box shows only counts of stored streams per user and the key's fingerprint, never a name or a value.
  - **Sent only where it belongs:** the login and headers go only to the host names the entry lists, decided again at every hop, so a redirect or
    a playlist piece on another host never carries them (like `curl`). Playlist tokens carry the entry's name, never a secret; nothing of an entry
    appears in a page, a log or an error message; headers that could break the request (`Host`, `Content-Length`, `Authorization` ...) cannot be set.
  - **Honest limit:** the key has to be readable by the server, so someone who can read both the data folder and the config (or the running process)
    can open the entries. The encryption protects a copy of the database, a backup or a leaked state file, not a compromised server.
- Traffic through the relay uses the server's upload bandwidth, which is why it is off by default and limited.

## Casting to TVs and Chromecasts (`cast = true`, off by default)

Casting adds media addresses and a small API; the code is `pluteus/cast.py` (tokens), `pluteus/castdevices.py` (the devices) and the routes in
`pluteus/app.py`. Pluteus connects only to the devices the owner listed in `[[cast_devices]]` by address; no request can name a device address.

- **Media addresses** (`/cast/<token>/<name>`): a TV or Chromecast cannot log in, so the address carries its own credential. The token is signed
  (HMAC-SHA256, key in `cast.key` in the data folder, owner-only permissions where the system supports it, never replaced if it exists but is
  unusable) and names **one file for one user**, for twelve hours. Whoever holds the address can read that one file until it lapses. The file is
  looked up again at every request with the user's **current** rights: a removed user, a folder closed since, or a deleted file ends it at once.
  The token is masked in the access and debug logs (`/cast/***/`); a reverse proxy in front of Pluteus may still log it. The route answers CORS
  with `*` because a receiver asks for it; the token, not the origin, protects the file. Only music and video types a device plays are offered.
- **The address a device is told to fetch from** is `cast_media_base` from the config, else the address the user opened the page with (behind
  `trust_proxy`, the forwarded host). It is checked to be a plain host and port, and `localhost` is refused. A signed-in user who sends a made-up
  `Host` header can therefore point a device at another host, but the token in it is only for a file that user can already read.
- **Who may cast:** every signed-in user, never the shared anonymous user (`anonymous_user`), narrowed per device with `users = [...]`. Starting
  or controlling playback needs the same login and the same cross-site check as any other write, and an app key (read-only) cannot start anything.
- **What a device reports** is shown only to users who may cast to it. Errors from a device are shown as a short sentence, capped in length.
- **Limits:** requests are capped at 16 KB; a device that does not answer is retried every 30 seconds in a background thread and never holds up the
  server or a page.
- **The network side:** the devices must be reachable from the server and the server from the devices, so this is for a trusted home network. A
  device on the network can use a media address it is given; do not publish the Cast port or the media route to the internet separately from the
  rest of the site.
