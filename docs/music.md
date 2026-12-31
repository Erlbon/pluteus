# Music, audiobooks and radio

## Play music

Open a song, or use the buttons above a folder:

- **Play all** plays the files in the folder and the folders below it.
- **Shuffle** plays them in random order, with the videos, and without what a mix leaves out (below). A film is a video too.

When a file ends, the next one in the folder starts. The music continues in the player bar when you open other pages. The player shows the
cover, title, artist, album, year, genre and track from the tags in the file.

- **Speed:** **-** and **+** change the speed, from 0.5x to 3x.
- **Skip:** the double triangles jump 30 seconds back or forward.
- **Lyrics** come from the tag, or from a `.lrc` file with the same name as the song.
- **Lock screen:** most phones show the controls there. The browser decides if the sound continues with the screen off.
- **About** opens the note about the artist or the album, if there is one. See [Notes](notes-format.md).

The browser must know the type of the file. Pluteus sends files as they are and does not convert them.

To play only the files in the folder itself, change **Play all and Shuffle on a folder** in **Settings**. You can hide the speed and sleep controls there too.

### Random mix

**Random mix** on the home page plays up to 50 files from all your libraries, picked at random. Choose **Music**, **Music and videos** or **Videos**.

- Pluteus opens a few random folders and takes files from them, so a song in a small folder comes up more often than one in a big folder.
- Films count as videos too. To keep them out, put an empty `.noshuffle` file in their folder.
- On a slow drive, or with little music among many other folders, a mix can have fewer than 50 files.
- Folders of linked servers are not in a mix.

### Videos in the player bar

The picture of a video shows under the player bar while you browse. It closes when a song starts, and opens again at the next video.

- **Play and pause:** click the picture. A double click fills the screen, and so does the button on the picture.
- **Sound only** hides the picture, and the sound goes on. Select **Picture** in the bar to get it back. The browser remembers your choice. The video is still sent in full.
- Subtitles and your place in the video are only on its own page.
- A file that the browser cannot play, such as some MKV files, is skipped, and a line under the bar says so.

### What a mix leaves out

**Random mix**, **Shuffle** and the random lists of [music apps](#music-apps-subsonic) leave out:

- **Folders with an empty file with the name `.noshuffle`**, and everything below them.
- **Folders with an empty file with the name `.kids`**, and everything below them. Users marked as a child on the [admin page](users-and-access.md) do get them.
- **Folders for adults**, for a user marked as a child.
- **Short songs**, such as sound effects. The limit is 45 seconds. To change it, or to switch it off with 0, open **Settings**.
- **Audiobooks** in `.m4b` files.

You still see these folders and files, and you can play them yourself or with **Play all**. If you select **Shuffle** in a marked folder itself, it plays.

## Playlists

1. Play a folder or a song.
2. Select the list button in the player bar. The queue opens: you can move songs, take songs off, or select a song to play it.
3. Choose what to save, and select **Save**. You can make a new playlist or add to one you have.

Your playlists are on the home page. Open one to play it, change the order, rename it or delete it. Only you see your playlists.

A song that you moved, renamed or deleted on the disk is not found by the playlist. The page says how many there are. Select **Take them off the list**
to remove them.

**Copies as files:** in **Settings**, choose **Keep a copy of each in the folder Playlists**. Pluteus then keeps an `.m3u` file for each playlist in the
folder `Playlists` of your upload folder. This goes one way: if you change such a file, the playlist does not change, and the next change to a playlist
writes the file again. You need an upload folder for this.

**Your own `.m3u` files:** a playlist file with relative paths opens as a playlist, in a library and in your upload folder:

```
#EXTM3U
#EXTINF:215,First song
Album/01 First song.mp3
../Other album/03 Third song.mp3
```

A path can go to another library through its name: from the top folder of a library, `../music/Artist/Song.mp3`. Full paths, such as `C:\Music\Song.mp3`, are left
out.

## Audiobooks

For `.m4b` files the player also has chapters, bookmarks and a sleep timer (15, 30 or 60 minutes, or the end of the file). Your place and your
bookmarks are saved on the server.

## Music apps (Subsonic)

Music apps such as Symfonium, Tempo, Substreamer, DSub and Ultrasonic can play your library. Android Auto works through such an app.

An administrator does this once:

1. Set `subsonic = true` under `[server]` in `config.toml`.
2. Restart Pluteus.
3. On the **Libraries** tab of the admin page, go to **Music apps (Subsonic)**. Untick the libraries that hold no music.
4. On the **Users** tab, [make an app key](users-and-access.md#app-keys) for each user.

Then, in the app:

- **Server address:** the address of the web site, for example `https://example.org/pluteus`.
- **User name:** your Pluteus user name.
- **Password:** the app key.

> [!WARNING]
> Use the app key in the app, not your real password. Some apps send the password in the address, where proxies can write it to a log. You can
> revoke a key at any time.

The apps see the same folders that you see on the web site. They cannot change the library.

### What works in the apps

- Artists, albums, songs, covers, lyrics, and a search for artists.
- A star in the app is the same as **Favourites** on the web site.
- A folder with the name `Radio` at the top of a library or of your uploads gives the internet radio list of the app.
- The play queue, and the place in it, is saved for each user.
- Playlists are the same as on the web site. Videos in them, and songs from a library that music apps may not see, are not shown in the app.

Pluteus does not make files smaller for mobile data. The search does not find albums or songs by name, except
the albums of an artist it finds. There is no list of the newest albums.

### How Pluteus finds artists and albums

Pluteus reads the folders. By default each top folder of a library is an artist, and the folders in it with songs are the albums. Disc folders
such as `CD1` belong to their album. Songs directly in the artist folder become an album with the name of the artist.

If your artists are deeper, tell Pluteus in one of these ways:

- **For a whole library:** set `artist_level = 2` on its `[[roots]]` entry, for `Letter/Artist/Album`.
- **For one folder:** put a file `about.md` in it, with this text at the top:

  ```markdown
  ---
  layout: letter/artist/album
  ---
  ```

The nearest `about.md` counts. For a folder of compilations, write `layout: album`: each album folder is then its own artist. A folder
with an `album.md` is one album, also when its songs are two folders down. [Library layout](library-layout.md) has examples.

The cover comes from the file, or from `folder.jpg` or `cover.jpg` in the folder.

## Radio

A radio station is a small text file (`.m3u`, `.pls` or `.url`) with the address of the stream:

```
#EXTM3U
#EXTINF:-1,My station
https://example.org/stream.mp3
```

Open the file to play the station.

### Find stations

You need an upload folder for this.

1. Open **Settings** and select **Find radio stations**.
2. Search, and listen to a station.
3. Tick the stations you want and save them.

Each station becomes a file in the `Radio` folder of your upload folder. Your browser searches the public directory radio-browser.info, and the server
downloads the logos.

> [!WARNING]
> Do not tick **overwrite existing** if you changed station files yourself. It replaces the files and their logos, and Pluteus
> keeps no copy.

### Folders with stations

A folder with mostly station files shows the logos in a grid, for radio and for [TV channels](video.md#tv-channels). It has a search box, a button for each country folder, and
**Random**.

- **Random** passes over stations for children, unless you are marked as a child or no other station shows. The station finder marks a station when the catalogue lists it
  under "kids" or "children". To mark one yourself, add `pluteus-audience="kids"` to the `#EXTINF` line of its file, or put an empty `.kids` file in its folder.
- **Show as an ordinary folder**, or **Show N other files too**, opens the normal list. There you can rename and delete files.
- **Edit logos** (only in your upload folder) puts a camera button on each station. Choose a PNG, JPEG or WebP picture. It replaces the old logo.
- The home page shows your `Radio` and `IPTV` folders in a box with the name **Live**.

### If a station does not play

- **The station uses `http://` and your site uses `https://`:** the browser blocks it. Use an `https://` address, or [the stream relay](video.md#the-stream-relay).
- **The station does not allow web pages:** the relay also helps here.
- **The type is not known to the browser:** MP3, AAC and Ogg streams work in most browsers.
