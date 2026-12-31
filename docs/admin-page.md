# The admin page

On the admin page you add libraries and users, lift login locks, and see how the server is doing.

> [!WARNING]
> Never route or forward the admin port (8101) to the internet. A person who signs in there can add users and share folders of the server.
> The page uses plain HTTP, so use it only on your own network.

## Open it

- **Windows and Linux programs:** the first start switches the page on. Open `http://127.0.0.1:8101/` on the same computer, or select
  **Admin page** in the tray menu.
- **Docker, or your own `config.toml`:** set `admin_port = 8101` under `[server]` and restart. In Docker also set `admin_host = "0.0.0.0"`, and
  publish the port on the LAN address only: `"<lan-address>:8101:8101"`.

Only users with `admin = true` can sign in. The browser shows its own login prompt.

In Docker, make the first administrator on the command line:

```bash
docker compose exec pluteus python -m pluteus user set NAME --admin --config /config/config.toml
```

The admin page has its own port, so a proxy that sends only the main port to the internet does not show it. An administrator who opens the
main site directly on the local network sees an **Admin** link in the top bar. The link does not show through a public address.

To open the page from other computers in your network, set `admin_host = "0.0.0.0"` and restart. Allow the port in the firewall for private
networks only.

## Status

The **Status** tab shows the version, the running time, the users, the sessions, the locked names and the backups. It also has these parts:

- **Services** lists the optional services. It shows if each one is on, the `config.toml` line that switches it on, and the address for apps.
- **Stream relay** shows the open streams, if the [relay](video.md#the-stream-relay) is on.
- **About pluteus, credits and the changelog** opens the page with the version, the licences and the changes in each version.

### Update check

The update check is off until you set `update_check = true` under `[server]` and restart. Pluteus then asks GitHub about once a day for the newest
version and for security notices. GitHub sees the address of your server. Pluteus sends nothing about your library or users, and it never
installs an update by itself.

A dot beside the version shows the result:

| Dot | Meaning |
|---|---|
| Green | You have the newest version |
| Yellow | A newer version exists, with a link to it |
| Red | Your version has a known security problem. Read the notice at the top and update. |
| Grey | The check is off or did not work |

### The status page for the addresses

The address `http://127.0.0.1:8080/status` on the server shows every address of the server with a QR code. It also shows the port, the
libraries and the last 20 lines of the log. On the server itself it needs no login, unless `trust_proxy` or `allowed_hosts` is set. From other computers only administrators can open it.
This page is new in the version after 0.9.30.

## Libraries

A library is a folder that Pluteus shows. The **Libraries** tab lists them, with their state and the free disk space.

To add a library:

1. Select **Browse folders…** and choose the folder, or type its path.
2. Type a name with letters, digits, `-` and `_`.
3. Select **Add library**.

The library is in use at once. Users with **All folders** see it immediately. For other users, tick it on the **Users** tab.

**Browse folders…** works only in a browser on the same computer as the server. In Docker, first mount the folder in `docker-compose.yml`.
Then type the path inside the container, for example `/library/music`. To get the folder picker in Docker, set
`library_bases = ["/library"]` in `config.toml`.

**Remove** takes a library off the list. Its files stay on the disk, and the reading positions stay on the server.
To use them again, add the library with the same name. Pluteus refuses to remove a
library while a user is limited to it. Change that user first.

These states need a look:

| State | What it means |
|---|---|
| **NOT available** | Pluteus cannot open the folder |
| **empty: drive not mounted?** | The whole library is empty. In Docker this happens when a drive was missing at the start. |
| **slow** | The folder takes a long time to open |
| **low disk space** | The disk is almost full |

The **Uploads** box shows the upload folder, the free space, and how much each user stores. The **Music apps (Subsonic)** box chooses which
libraries [music apps](music.md#music-apps-subsonic) see.

### When Pluteus writes to a library

Pluteus reads your libraries and does not change them. There is one exception: the notes about a folder, such as `artist.md`.

> [!WARNING]
> With `notes = "edit"` on a library, users with the **Notes** right can write, replace and delete its note files. Pluteus keeps no older
> copy of a note. Make a backup of your notes before you set it. To undo it, remove the line and restart.

Both conditions must be true: the line `notes = "edit"` under that `[[roots]]` entry in `config.toml`, and the right of the user. No other file is
changed. See [Notes](notes-format.md#who-can-write-a-note).

## Security

- **Wrong passwords and locks** shows the names that failed to log in. **Clear** lifts a lock at once.
- **Known devices** shows the browsers that signed in before, with the last address. **Forget** removes one.
- **Sign out everywhere** ends every session of a user and removes the known devices. Use it when another person can know the password, and then
  change the password.

## Users

Here you add users, change passwords, choose folders and rights, make app keys, and remove users. A change works within a few seconds. You
cannot remove yourself or the last administrator. See [Users and access](users-and-access.md).

The tab also has **Server users** and **Linked servers**. With them, two Pluteus servers can connect to each other. A linked server's folders show
on the home page of the users you tick. The place in a linked book is kept on this server, for each user. It is sent to the other server only on a link
between your own servers, marked on both sides (**One of my own servers**): the other server then keeps it under the user's name, a place it could not take
goes over soon after it answers again, and a place saved before the mark goes over when its book is next opened. **Remove** deletes the key and the places kept here.

1. On the server that shares, add a server user and choose its libraries.
2. Select **Make an invite** and copy the code. It works once, for ten minutes.
3. On the other server, select **Paste an invite** and paste the code.
4. Under **Seen by**, tick the users who may open that server's folders, or **Everyone**, then select **Save**. Nobody sees a linked server until you do.
   Everyone you tick reads as one guest of the other server, so adult folders still go only to users with the adult right here.

For a server you run yourself you can link it as **one of your own**, so each user reads there under their own name:

1. On the server that shares, tick **One of my own servers: it may say who is reading** on the server user's row, or when you add it, and select **Save**.
2. On the other server, tick **One of my own servers: tell it who is reading** on the linked server's row and select **Save**. You do not need a new invite.

Both ticks are needed. With only the first, the link stays a guest link. With only the second, the pages of that server say it has not marked the link and show nothing.
A user then reads there as the user of the same name, and sees only what both the link and that user may open: the libraries both allow, adult folders only when both
have the right. A name that is not a user there is refused ("Home has no user named bob"). Administrators read as ordinary users, so a `.private` folder opens only
for a user the file names. Someone who signed in nowhere (`anonymous_user`) is never named. Linking again with a new invite starts with the second tick off.

On a link marked on both sides you can also **import users** from the other server, so the same names exist on both:

1. On the server that shares, select **Open a copy of the users for 10 minutes** on the server user's row. It closes by itself.
2. On the other server, select **Import users** on the linked server's row. The list shows each user, the folders that match by name, the folders that have no match
   here (left out), and the rights. A name that is already a user here is left as it is.
3. Untick anyone you do not want, then select **Import the ticked users**.

An imported user signs in with the same password as on the other server (a password changed later on one server is not changed on the other). Adult, uploads, notes and child
come along. Administrator never does (give it on this page), and neither do app keys: the user makes new ones. The copy hands over password hashes, so open it only
for a server you run yourself.

> [!WARNING]
> Give an invite only to the administrator of the other server. A person with the code can read the libraries of that server user.
> **Revoke** stops the link at once.

## Debug

Use this tab when something does not work and the log does not say why.

1. Select **Switch on for 15 minutes**.
2. Do the thing that fails.
3. Read the lines on the tab, or select **Download diagnostics** and add the file to your report.

The lines show what was asked and why a login was refused. They never hold passwords, keys or cookies. They do hold user names, addresses and
file names, so read the file before you send it to a person.

## The admin window

On a computer with Python, the command `python -m pluteus admin` opens a small window. It changes the file `config.toml`, not the running
server.

- **Users:** the same work as on the admin page.
- **Config file:** the whole file as text. **Check** tells you if it is valid. **Save** checks it first and keeps the old file as
  `config.toml.bak`.

You can open the file of another computer through a network drive. A running server reads changed users within seconds. Other changes need a
restart.

## Changes in config.toml

Settings that are not on the admin page are in `config.toml`. [config.example.toml](../config.example.toml) explains each one.

1. Open `config.toml` in the settings folder.
2. Change the setting. Keep server settings under `[server]`: each setting belongs to the `[...]` line above it.
3. Check the file: `pluteus check-config --config config.toml`
4. Restart Pluteus.

Each time Pluteus itself changes the file, it keeps the file before the change as `config.toml.bak`. It keeps one such copy.
