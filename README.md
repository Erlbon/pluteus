# Pluteus

Pluteus is a small server for your own books, comics, music and video. It shows the folders on your disk as they are, in a web browser and in
reader apps. Each person has a login, and there is no library to scan or import.

See the [screenshots and the tour](https://erlbon.github.io/pluteus/).

## Download

Get the [latest release](https://github.com/Erlbon/pluteus/releases/latest):

| File | For |
|---|---|
| `Pluteus-Setup-<version>.exe` | Windows: the installer. Pluteus runs in the tray, beside the clock. |
| `pluteus.exe` | Windows: one file, with no installation. |
| `pluteus-linux-x86_64.tar.gz` | Linux: one program, and a systemd unit to start it at boot. |

To use Docker, see [Running Pluteus in Docker or from source](https://github.com/Erlbon/pluteus/blob/main/docs/running.md).

## What it can do

- **Read in the browser:** EPUB books, comics (CBZ, CBR, CB7, CBT) and PDF. Pluteus keeps your place on every device.
- **Play in the browser:** music, audiobooks, video, radio stations and TV channels.
- **View other files:** pictures, text, Markdown, tables, zip files, and Word, Excel and PowerPoint files.
- **Reader apps:** Pluteus is an OPDS catalogue, for apps such as KOReader, Moon+ Reader and PocketBook.
- **More apps** (off until you switch them on): music apps and Android Auto, KOReader sync, Kobo sync, and WebDAV.
- **Users:** each user has a password and a list of folders. You can hide private and adult folders.
- **Uploads:** each user can have a personal upload folder.
- **Notes:** a Markdown file in a folder shows on the page of that folder.
- **Quick share:** one command shares a folder on your network and shows a QR code.

Pluteus has no search across the whole library and no "recently added" list. Both need an index, and Pluteus has none.

## What you need

- 64-bit Windows 10 or later, Linux on x86_64, or Docker.
- Your files in folders on a disk that this computer can read. A network share also works.
- For CBR and CB7 comics on Linux: the tool `bsdtar` (package `libarchive-tools` on Debian and Ubuntu). Windows has it.

## Before you start

> [!WARNING]
> Do not open Pluteus to the internet without HTTPS. Pluteus itself uses plain HTTP, so other people can read the passwords on the way.
> First do the steps in [Opening Pluteus to the internet](https://github.com/Erlbon/pluteus/blob/main/docs/internet.md).

> [!WARNING]
> Never forward the port of the admin page (8101) to the internet. On that page a person can add users and share folders of your computer.

- **Your home network:** after the first start, other devices on your network can open the login page. Use a long password.
- **Your libraries:** Pluteus only reads them. The one exception is a library where you set `notes = "edit"`. Then users with the **Notes**
  right can write, replace and delete the note files in it.
- **Your uploads:** a file that you delete in your upload folder is gone at once. It does not go to the Recycle Bin (the Trash on Linux
  and macOS).

## First steps

On Windows, with the installer:

1. Run `Pluteus-Setup-<version>.exe`. The program is not code-signed, so Windows SmartScreen can stop it.
2. If SmartScreen stops it, select **More info**, then **Run anyway**.
3. Choose the folder for the settings and data (in versions after 0.9.30). A folder on a data drive survives a new installation of Windows.
4. Finish the setup. A page opens in your browser.
5. Type a name and a password of at least 8 characters for the administrator. Select **Create and start**.
6. If Windows Firewall asks, allow **Private networks** only.
7. Sign in on the admin page that opens.
8. On the **Libraries** tab, select **Browse folders…** and choose a folder.
9. Type a name for the library and select **Add library**.
10. Click the Pluteus icon beside the clock. The library opens in your browser.

On Linux, unpack the file and run `./pluteus` in a terminal. It asks the same questions there, then opens the admin page.

Then open Pluteus on another device:

- **In a browser:** `http://<address of this computer>:8080/`
- **In a reader app:** add the catalogue `http://<address of this computer>:8080/opds`, with your user name and password.

If port 8080 or 8101 is in use at the first start, Pluteus takes the next free port. The settings file `config.toml` shows the ports.

## Guides

| Page | What it tells you |
|---|---|
| [Installing](https://github.com/Erlbon/pluteus/blob/main/docs/installing.md) | Windows and Linux, the settings folder, updates, backups, removal |
| [Docker or from source](https://github.com/Erlbon/pluteus/blob/main/docs/running.md) | Docker, Python, starting at boot |
| [The admin page](https://github.com/Erlbon/pluteus/blob/main/docs/admin-page.md) | Libraries, users, status, security |
| [Users and access](https://github.com/Erlbon/pluteus/blob/main/docs/users-and-access.md) | Passwords, app keys, private and adult folders, login locks |
| [Opening Pluteus to the internet](https://github.com/Erlbon/pluteus/blob/main/docs/internet.md) | HTTPS with Caddy, and what to check first |
| [Reading](https://github.com/Erlbon/pluteus/blob/main/docs/reading.md) | Books, comics, PDF and other files in the browser |
| [Music, audiobooks and radio](https://github.com/Erlbon/pluteus/blob/main/docs/music.md) | The player, music apps, Android Auto, radio stations |
| [Video and TV channels](https://github.com/Erlbon/pluteus/blob/main/docs/video.md) | Movies, subtitles, live channels, the stream relay |
| [Casting](https://github.com/Erlbon/pluteus/blob/main/docs/cast.md) | Playing on a TV or a Chromecast |
| [Kobo and KOReader](https://github.com/Erlbon/pluteus/blob/main/docs/kobo.md) | E-readers, with or without a cable |
| [Apps](https://github.com/Erlbon/pluteus/blob/main/docs/apps.md) | OPDS, WebDAV, and the apps that were tried |
| [Uploads](https://github.com/Erlbon/pluteus/blob/main/docs/uploads.md) | Personal upload folders, and sharing from Android |
| [Quick share](https://github.com/Erlbon/pluteus/blob/main/docs/quick-share.md) | Sharing a folder with one command |
| [Notes](https://github.com/Erlbon/pluteus/blob/main/docs/notes-format.md) and [library layout](https://github.com/Erlbon/pluteus/blob/main/docs/library-layout.md) | Notes about an artist, an author or a series |
| [config.example.toml](https://github.com/Erlbon/pluteus/blob/main/config.example.toml) | Every setting, with an explanation |

The [changelog](https://github.com/Erlbon/pluteus/blob/main/pluteus/CHANGELOG.md) lists what changed in each version. To work on the program
itself, read [Developing Pluteus](https://github.com/Erlbon/pluteus/blob/main/docs/DEVELOPING.md).

## Help and contact

Questions, bugs and ideas: [open an issue](https://github.com/Erlbon/pluteus/issues).

Report a security problem in private: see [Security](https://github.com/Erlbon/pluteus/blob/main/SECURITY.md).

## Licence

MIT, see [LICENSE](LICENSE). The included scripts of other makers keep their own licences: epub.js (BSD-2-Clause), JSZip (MIT), and
pdf.js, hls.js and mpegts.js (Apache-2.0). The licence texts are in `pluteus/static/vendor/`.

A *pluteus* is the sloping reading desk of a medieval library. Say "PLOO-tee-us".
