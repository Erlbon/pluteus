# Users and access

Each person has a user name, a password and a list of folders. An administrator adds the users. People cannot make an account themselves.

## Add a user

1. Open the [admin page](admin-page.md) and select the **Users** tab.
2. Type a name and a password of at least 8 characters.
3. Tick the folders for this user, or **All folders (also ones added later)**.
4. Tick the rights that the user needs.
5. Select **Add user**.

A user with no folders sees nothing.

| Right | What it allows |
|---|---|
| **May see adult folders** | Folders with the `.adult` marker |
| **Personal upload folder** | An own folder for [uploads](uploads.md) |
| **May write shared notes** | Writing, replacing and deleting notes in libraries with `notes = "edit"` |
| **May use this admin page** | Everything on the admin page, and all private folders |
| **A child** | [Random mix and Shuffle](music.md#what-a-mix-leaves-out) also take from folders with the `.kids` marker, and never from adult folders. It changes nothing in what the user can open |

> [!WARNING]
> Give the admin right only to people you trust completely. An administrator can share any folder that the server can read, and can change
> the password of every user.

> [!WARNING]
> Use a long password for every user if people can reach the server from the internet. The minimum of 8 characters is not enough there.

## Remove a user

> [!WARNING]
> You cannot undo this. When you remove a user, Pluteus deletes their reading positions, bookmarks, lists, settings, stored streams and app
> key. To keep the user but stop all logins, change the password and revoke the app key.

1. On the **Users** tab, select **Edit** beside the user.
2. Select **Remove user** and read the question.

Three more things to know:

- The upload folder of the user stays on the disk. A new user with the same name gets that folder. Move or delete it first.
- The same data is deleted when a name disappears from `config.toml` while the server runs. So a new name in the file counts as a new user.
- If you remove a user from the file while the server is stopped, the reading positions stay. A new user with the same name gets them.

The only way back is a daily copy of the whole state file. See [Backups](installing.md#backups).

## Users on the command line

These commands change `config.toml`. They keep your comments, and they save the old file as `config.toml.bak`. A change that makes the file
invalid is refused.

```powershell
pluteus user list   --config config.toml
pluteus user add    maria --config config.toml --all-roots --adult     # asks for a password
pluteus user add    guest --config config.toml --roots books
pluteus user set    guest --config config.toml --roots books,comics    # or --all-roots
pluteus user set    maria --config config.toml --password              # asks for a new password
pluteus user set    maria --config config.toml --no-adult --no-upload
pluteus user remove guest --config config.toml                         # asks first
```

- From the source code, write `python -m pluteus` instead of `pluteus`.
- The other options of `user set` are `--adult`, `--upload`, `--admin` and `--no-admin`.
- For scripts, `--password-stdin` reads the password from the input, and `--yes` removes a user without a question.
- A running server uses the change within a few seconds. A removed user stops working at once.

## App keys

An app key is a long random password for apps. With it, the app does not store the real password. It works for reader apps (OPDS), music apps,
KOReader sync, Kobo sync and WebDAV.

1. On the **Users** tab, select **Edit** beside the user.
2. Select **Make a key**.
3. Copy the key into the app as the password, with the user name. The page shows the key only once.

With a key, an app can only read the libraries. It cannot upload, change files or open the admin page. An app can still save its own
data for the user: a reading position, a play queue, favourites and playlists.

Each user has one key. A new key stops the old one, so every app of that user then needs the new key. **Revoke the key** stops it at once.

> [!WARNING]
> Keep the data folder and its backups private. The app keys are in `state.sqlite3` and in the daily copies as plain text, because music apps
> and KOReader need that. If a copy gets into the wrong hands, revoke the keys.

## Hide a folder

Put an empty file with one of these names in a folder. It works for the folder and everything below it.

| File | Who can open the folder | Who sees it in the list |
|---|---|---|
| `.adult` | Users with **May see adult folders** | The same users |
| `.private` | Administrators, and the users named in the file | The same users |
| `.hidden` | Each user of the library who has the address | Only the users named in the file |

- To name users, write one name on each line of the file. A line can also hold names with commas between them. `#` starts a comment.
- For other people, an adult or private folder looks as if it does not exist.
- When private folders are inside each other, each `.private` file must allow the user.
- A change works after about one minute.
- You can change the file names with `adult_marker`, `private_marker` and `hidden_marker` in `config.toml`.
- A `.kids` file hides nothing. It only keeps a folder out of [random mixes](music.md#what-a-mix-leaves-out). You can change its name with `kids_marker`.

> [!WARNING]
> Do not use `.hidden` to protect a folder. It only leaves the folder out of the lists. Use `.private` for that.

## When a login is locked

Pluteus locks a user name after 5 wrong passwords within 5 minutes. The first lock takes 5 minutes. The next ones take 30 minutes, 3 hours, and
then 6 hours. After a day without mistakes, or after a good login, the count starts again.

- **To lift a lock now:** select **Clear** on the **Security** tab of the admin page.
- **Known devices:** a browser that signed in before is not stopped by the lock. Its own mistakes count only for that browser.
- **Reader apps** with a password that worked in the last 14 days continue to work.
- A restart of Pluteus clears all locks.

## Apps that cannot log in

Some apps have no field for a user name. Use an [app key in the address](apps.md#an-app-that-sends-no-login) for them.

The setting `anonymous_user = "guest"` is another way. Each request without a login then counts as the user `guest`.

> [!WARNING]
> Do not use `anonymous_user` on a server that people can reach from the internet. Everyone can then read the folders of that user without
> a password. Give the user few folders, and never the adult right. To undo it, remove the line and restart.

All people who use it share the same reading positions and lists.
