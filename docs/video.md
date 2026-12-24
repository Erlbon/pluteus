# Video and TV channels

## Movies

Open a video to play it. Pluteus sends the file as it is, so the browser must know its type. MP4 with H.264 works in current browsers. MKV and
MOV files play only in some.

- **Play and pause:** click the picture. A double click fills the screen.
- **Your place** is saved on the server.
- **The next video** in the folder starts when one ends.
- **The cover** is `cover.jpg` or `folder.jpg` in the folder, or a cover inside an MKV file.

### Subtitles

Put a `.srt` or `.vtt` file beside the video, with the same name:

```
Movie.mkv
Movie.srt
Movie.en.srt
Movie.no.forced.vtt
```

The **CC** button goes through the languages, and off. Pluteus does not show subtitles inside the video file, or `.ass` and `.sub` files.

### On a TV

- **A browser on the TV:** open **Settings** and select **Turn on for this device** under **TV mode**. The buttons get larger, and the arrow keys of the remote
  control move between them.
- **Kodi:** add Pluteus as a [WebDAV](apps.md#webdav) source.
- **A Chromecast:** see [Casting](cast.md).

## TV channels

A TV channel is a small text file with the address of a live stream, like a [radio station](music.md#radio). Addresses that end in `.m3u8` or `.ts` open
in the video player. There is no programme guide.

You need an upload folder to save channels.

1. Open **Settings** and select **Find TV channels**.
2. Search the public list, or import your own M3U playlist.
3. Tick the channels you want and save them.

The channels go to the `IPTV` folder of your upload folder. Keep them out of a folder with the name `Radio`.

> [!WARNING]
> Do not tick **overwrite existing** if you changed channel files yourself. It replaces the files and their logos, and Pluteus
> keeps no copy.

When you leave the page of a channel, its sound continues in the player bar. To stop that, change **Live TV: when I leave the channel page** in **Settings**.

Many channels play only through the relay, because their servers do not allow web pages or use plain `http://`.

## The stream relay

With the relay on, Pluteus fetches a radio or TV stream and sends it to the browser. The relay is off by default. It uses the internet
connection of your server for each stream.

> [!WARNING]
> Before you switch the relay on, think about who has an upload folder on your server. Each of these users can play streams through your internet connection. To
> undo it, remove the line and restart.

1. Set `relay = true` under `[server]` in `config.toml`.
2. Restart Pluteus.

| Setting | Default | What it does |
|---|---|---|
| `relay_streams_user` | 2 | The most streams that one user can have open |
| `relay_streams_total` | 6 | The most streams in all |
| `relay_allow` | none | Servers on your own network that the relay can use, as `["192.168.1.99:9191"]` |
| `relay_key` | none | A passphrase that protects the stored logins |

Pluteus refuses streams from your own network, unless `relay_allow` lists the server.

> [!WARNING]
> Add a server to `relay_allow` only if all users can use its streams. Pluteus then also fetches playlists and logos from it for them.

### Streams that need a login

1. Open **Settings** and select **My streams**.
2. Type a name, the login or the headers, and the host names that can get them.
3. Add `pluteus-stream="Name"` to the `#EXTINF` line of the station file.

Pluteus stores these logins encrypted and never shows them again.

> [!WARNING]
> Keep a copy of the key, or you lose the stored logins. The key is `relay_key` in `config.toml`, or the file `relay.key` in the data folder. The
> daily backups do not hold it.
