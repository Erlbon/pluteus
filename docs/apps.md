# Apps

Reader apps, file managers and music apps can use your library. They see the same folders as you do on the web site, and they can only read.

| App | Address | Switch it on with |
|---|---|---|
| Reader apps (OPDS) | `http://<address of the server>:8080/opds` | Always on |
| Music apps | The address of the web site | `subsonic = true`, see [Music](music.md#music-apps-subsonic) |
| File managers, Kodi, VLC (WebDAV) | `http://<address of the server>:8080/dav/` | `webdav = true` |
| KOReader sync | The address of the web site and `/kosync` | `kosync = true`, see [KOReader](kobo.md#koreader) |
| Kobo | The address of the web site and `/kobo/<app key>` | `kobo = true`, see [Kobo sync](kobo.md#kobo-sync) |

Write each setting under `[server]` in `config.toml` and restart Pluteus. Use an [app key](users-and-access.md#app-keys) as the password, so that the
app does not store your real one.

> [!WARNING]
> Outside your home, use only an `https://` address in your apps. With `http://`, other people can read your password on the way. See
> [Opening Pluteus to the internet](internet.md).

## Reader apps

Add a catalogue (OPDS) in the app, with the address, your user name, and the app key as the password. The catalogue shows folders, EPUB books, comics and
PDF files. It also shows your **Favourites** and **Read next** lists.

- **Covers** show if an administrator sets `thumbnails = true`.
- **Comics** can open page by page, without a download, in apps that support page streaming (OPDS-PSE). To switch this off, set `opds_pse = false`.
- Apps that ask for OPDS 2.0 get it. Other apps get OPDS 1.2.

### An app that sends no login

Some apps do not send the user name and password. Put the app key in the address:

```
https://<your Pluteus address>/k/<app key>/opds
```

> [!WARNING]
> Keep this address as secret as a password. A person who has it can read your books. A proxy can also write it to its log. To stop it, revoke the app
> key on the admin page.

## WebDAV

With `webdav = true` you can open the library as a drive:

- **Windows Explorer:** select **Map network drive**, or **Add a network location**. Windows sends a password only over HTTPS, unless you
  change a setting in the registry.
- **macOS Finder:** select **Go**, **Connect to Server**.
- **Android file managers, Kodi and VLC:** add a WebDAV source.

The drive is read only: you cannot save, delete or move files on it. A folder shows at most 5000 entries.

## Apps that were tried

| App | Result |
|---|---|
| PocketBook Reader (Android) | Shows the folders and downloads EPUB books. Type the login in the fields of the app, not in the address. Over HTTPS from outside it sent no login: use the key in the address. |
| Tempo (Android) | Shows and plays the music. Seeking and the next song work. |
| Ultrasonic with Android Auto | Plays in the car. |
| Kodi on Google TV, with WebDAV | Works. |
| TV Bro (a browser for Android TV) | Shows the folders, and plays MP4 videos and TV channels. |

Not tried yet: KOReader, apps on iOS, other OPDS and Subsonic apps, WebDAV in Explorer and Finder, page streaming, and casting to a real device. If you
try one, [tell us how it went](https://github.com/Erlbon/pluteus/issues).
