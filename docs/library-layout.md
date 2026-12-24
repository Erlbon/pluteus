# Library layout: which note goes where

Pluteus works with any folders. You do not have to change yours. This page shows layouts that work well with [notes](notes-format.md) and with music
apps. The layouts are proposals.

## Music

```
Music/
  Rock/                    optional: you can keep the artists directly below Music
    about.md               a note about the genre, with "layout: artist/album" at the top
    Artist/
      artist.md            the artist: who, when, where
      Album (Year)/
        album.md           the album
        01 Song.mp3
```

The **About** link in the player looks in the folder of the song and up to three folders above it. It uses `artist.md` or `album.md` first, and then
`about.md`.

### Tell music apps where the artists are

Put an `about.md` in the folder, with a `layout` line at the top:

```markdown
---
layout: letter/artist/album
---
Bands, sorted by first letter.
```

| Your folders | The line |
|---|---|
| `Bands/A/Artist/Album` | `layout: letter/artist/album` |
| `Hip-hop/France/Artist/Album` | `layout: country/artist/album` |
| `Soundtracks/Album` | `layout: album` |

The nearest `about.md` counts. A folder without one uses the setting `artist_level` of the library. The default is that the top folders are the artists.

An `album.md` in the folder of a box set makes the whole box one album, also when its songs are in `Disc 1/Album/`.

### Soundtracks and compilations

A folder with albums of many artists is a collection. Give it an `about.md`, and no `artist.md`:

```
Music/
  Soundtracks/
    about.md
    Example Film (1982)/
      album.md
      01 Main Titles.mp3
```

If there is no `.md` note, Pluteus reads `artist.nfo` and `album.nfo`. Kodi, Plex, Lidarr and MusicBrainz Picard write these files.

## Books

```
Books/
  Science Fiction/
    about.md               a note about the genre
    Space Opera/
      about.md
      Author, Name/
        author.md          the author
        Book Title.epub
```

If there is no `.md` note, Pluteus reads the description in `metadata.opf`, a file of Calibre.

## Comics

```
Comics/
  3 - Example Publisher (1961-2012)/
    about.md                          the publisher
    Example Series (1963-)/
      series.md                       the series
      Issue 001.cbz
  _Crossovers/                        a group that belongs to no single series
    about.md
```

A folder name that starts with `_` means a group, not a series or a publisher. Give it an `about.md`. Pluteus itself gives the `_` no meaning.
