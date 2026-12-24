# Installing Pluteus on Windows and Linux

This page is for the downloaded programs. For Docker, or to run Pluteus with Python, see [running.md](running.md).

All downloads are on the [releases page](https://github.com/Erlbon/pluteus/releases). They hold the same program.

## Windows: the installer

1. Run `Pluteus-Setup-<version>.exe`.
2. If Windows SmartScreen stops it, select **More info**, then **Run anyway**. The program is not code-signed.
3. Choose the settings and data folder. See [The settings folder](#the-settings-folder).
4. Finish the setup. A page opens in your browser.
5. Make the administrator account on that page.
6. If Windows Firewall asks, allow **Private networks** only.

The setup needs no administrator rights. It installs Pluteus for you alone, in `%LOCALAPPDATA%\Programs\Pluteus`.

### The tray icon

Pluteus runs in the tray, beside the clock. Click the icon to open Pluteus. Right-click it for this menu:

| Menu item | What it does |
|---|---|
| **Open Pluteus** | Opens the library in your browser |
| **Admin page** | Opens the admin page |
| **Start when I log on** | Switches the automatic start on or off |
| **Show the log** | Opens `pluteus.log` from the settings folder |
| **Quit Pluteus** | Stops the server |

If the server stops by itself, the tray program starts it again.

Pluteus runs as you. It can read the network shares (`\\server\share`) and mapped drives (`Z:`) that you can read in Explorer. It does not run
when you are logged off. For a server that starts at boot, see [running.md](running.md#start-pluteus-automatically).

## Windows: one file

1. Put `pluteus.exe` in a folder of your choice.
2. Double-click it. A window with text opens, and then a page in your browser.
3. Make the administrator account on that page.

Pluteus runs while the window is open. Press Ctrl+C in the window to stop it.

## Linux

The program runs on x86_64 systems with glibc 2.28 or later. Most current distributions have it.

1. Unpack the file: `tar xzf pluteus-linux-x86_64.tar.gz`
2. Go to the folder: `cd pluteus`
3. Start the program: `./pluteus`
4. Answer the questions in the terminal: a name, a password, and a folder with books or comics (optional).

The password does not show while you type it. Then the server starts, and the admin page opens in your browser.

CBR and CB7 comics need the tool `bsdtar`. On Debian and Ubuntu, install it with `sudo apt install libarchive-tools`.

For a server that starts at boot, see [running.md](running.md#start-pluteus-automatically). For a permanent server we recommend Docker.

## After the first start

- Other devices on your network can open the login page at once. The address is `http://<address of this computer>:8080/`.
- Only this computer can open the admin page, at `http://127.0.0.1:8101/`.
- If you gave no folder, Pluteus makes an empty library with the name `library`. Add your own folders on the **Libraries** tab.
- If port 8080 or 8101 was in use, Pluteus took the next free port. Look in `config.toml`.
- In versions after 0.9.30, `http://127.0.0.1:8080/status` shows the addresses of the server with a QR code for each.

When you start the program again, it uses the same settings and asks nothing.

## The settings folder

This folder holds your settings, users, reading positions, uploaded files and daily backups.

| System | Standard folder |
|---|---|
| Windows | `%APPDATA%\Pluteus` |
| Linux and macOS | `~/.config/pluteus` |

> [!WARNING]
> Do not keep the only copy of this folder on the Windows drive. A new installation of Windows can delete your profile and this folder
> with it. Choose a folder on a data drive (for example `F:\Pluteus`), or make a copy before you reinstall.

The installer asks for the folder (in versions after 0.9.30). After you reinstall Windows, run the setup again and choose the same folder.
Pluteus then uses the `config.toml` that is in it.

- The setup keeps your choice in the user variable `PLUTEUS_HOME`. On every system you can set this variable yourself.
- The folder must be outside the program folder, because an update replaces the program folder.
- If the drive is not there when you log on, the tray program waits for it.

### Move the settings folder

> [!WARNING]
> Quit Pluteus before you move or copy this folder. A copy made while the server runs can be damaged. Keep the old folder until the
> new one works.

1. Quit Pluteus.
2. Copy the folder to its new place.
3. Open `config.toml` in the new folder.
4. Change `data_dir` to `"data"` and `uploads_dir` to `"uploads"` if they are full paths to the old folder.
5. Run the setup again and choose the new folder.
6. Open Pluteus and check your users and reading positions.
7. Delete the old folder.

A path that is not a full path starts at the folder that holds `config.toml`. This works in versions after 0.9.30. In version 0.9.30 and earlier,
write the full path of the new folder in step 4.

## Backups

About once a day Pluteus copies its state file to `backups` in the data folder. It keeps the last 7 copies. The state file holds
logins, reading positions, bookmarks, lists and app keys.

The daily copies do **not** hold these things:

- `config.toml` (users, passwords and settings);
- the uploaded files;
- `relay.key`, which opens the stored logins of streams and linked servers;
- your libraries.

To be safe, quit Pluteus and copy the whole settings folder to another disk.

> [!WARNING]
> Keep the settings folder and its copies private. The state file holds the app keys as plain text, and `config.toml` holds the password hashes.

### Go back to a daily copy

> [!WARNING]
> Keep the present state file until the older copy works. Everything that changed after the older copy was made is missing from it.

1. Quit Pluteus.
2. In the data folder, rename `state.sqlite3` to `state-old.sqlite3`.
3. Move `state.sqlite3-wal` and `state.sqlite3-shm` to another folder, if they are there.
4. Copy the newest file from `backups` to the data folder.
5. Rename the copy to `state.sqlite3`.
6. Start Pluteus.

## Update

- **Installer:** run the newer setup. It stops Pluteus, replaces the program and keeps your settings.
- **One file, or Linux:** stop Pluteus and replace the file.

The admin page can tell you about new versions. See [the update check](admin-page.md#update-check).

## Remove Pluteus

1. On Windows, open **Settings**, **Apps** and remove Pluteus. For the single file, delete the file.
2. Delete the settings folder if you no longer need it (optional).

> [!WARNING]
> Look in the `uploads` folder before you delete the settings folder. It holds the files that users uploaded. The uninstaller never
> deletes the settings folder, so nothing is lost until you delete it yourself.
