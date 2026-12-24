# Uploads

Each user can have a personal upload folder. It shows as the top folder **uploads**, in the browser and in reader apps. Nobody else sees it on
the site. The administrator of the server can open it on the disk.

## Switch uploads on

The Windows and Linux programs switch uploads on at the first start. With your own `config.toml`:

1. Set `uploads_dir` under `[server]`, for example `uploads_dir = 'D:\pluteus-uploads'`.
2. Restart Pluteus.

The upload folder must be outside your libraries and outside the data folder. Pluteus does not start if they overlap. For a user without an
upload folder, untick **Personal upload folder** on the **Users** tab.

| Setting | Default | What it does |
|---|---|---|
| `upload_max_mb` | 4096 | The largest file, in MB |
| `upload_quota_mb` | 0 | How much one user can store, in MB. 0 means no limit. |

Pluteus always keeps 512 MB of the disk free.

## Upload files

1. Open **uploads** and go to the folder you want.
2. Choose one or more files.
3. Select **Upload**.

You can also make folders and rename files there. An upload never replaces a file: if the name exists, the new file gets ` (1)` after its name. An upload
that stops halfway leaves no file.

Pluteus changes names that Windows cannot store. For example, `:` and `?` become `_`.

Pluteus does not move uploads into your libraries. Move the files yourself, on the disk of the server.

## Delete files

> [!WARNING]
> A file that you delete here is gone at once. It does not go to the Recycle Bin (the Trash on Linux and macOS), and Pluteus keeps no copy. Its
> daily backups do not hold uploaded files.

- You can delete a folder only when it is empty.
- When you delete a radio or TV station, its logo is deleted too.
- Only files in your own upload folder can be deleted. The site has no way to delete a book, a song or a video in a library.

## Share from Android

When you install Pluteus as an app on an Android phone, it can show in the Share menu. A shared file goes to the top of your upload folder.

1. Set up [HTTPS](internet.md). Chrome installs apps only from a secure address.
2. In Chrome, open Pluteus and sign in.
3. In the menu of Chrome, select **Install app**, or **Add to Home screen** and then **Install**.
4. In another app, select a file, then **Share**, then Pluteus.

On the one phone where this was tried, Chrome refused to install the app. The reason is not known. A shortcut on the home screen works, and so do
uploads from the page. If Chrome refuses, set `share_target = false`, restart and try again. The app then installs without the Share menu entry.

## Radio and TV stations

The pickers in **Settings** save stations in your upload folder. See [Radio](music.md#radio) and [TV channels](video.md#tv-channels).
