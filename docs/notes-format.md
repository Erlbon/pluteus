# Notes about a folder

A note is a short Markdown file in the folder that it describes. Pluteus shows it on the page of the folder. The music player links to it, and
music apps show it as the biography of the artist.

You can write notes with any text editor, or in the browser.

## The files

| File name | Where Pluteus shows it |
|---|---|
| `artist.md`, `author.md`, `series.md`, `album.md`, `about.md` | At the top of the folder page. If there are more, the first one in this order counts. |
| `README.md`, `index.md` | At the bottom of the folder page |
| `artist.nfo`, `album.nfo`, `metadata.opf` | At the top, only if the folder has no note from the first row |

Capital letters in the file name make no difference.

If a folder has none of these files, but has exactly one `.epub` or `.cbz`, the page shows the description inside that book. For an EPUB
this is `dc:description`. For a CBZ it is the Summary in `ComicInfo.xml`.

Other `.md` and `.txt` files are normal documents. They open as a page of their own.

## Who can write a note

When you add or change a note in the browser, Pluteus normally saves your own copy. It goes to your upload folder, in
`Notes/<library>/<folder>/artist.md`. Only you see it, and you see it in place of the note in the library. For this you need an upload folder.

An administrator can also allow shared notes. Pluteus then writes the file into the library itself, for everyone who sees the folder. Two things
are necessary:

1. In `config.toml`, the library has the line `notes = "edit"`, and Pluteus can write to its folder.
2. The user has the right **May write shared notes** on the **Users** tab of the admin page.

> [!WARNING]
> Shared notes change files in your library. Saving replaces the old note, and removing deletes the file. Pluteus keeps no older copy, and you
> cannot get the text back. Make a backup of your notes first.

Pluteus writes only the note files of the first row and `README.md`. If the file changed after you opened the page, Pluteus does not save, so
that no other change is lost. A note in the editor can be 64 KB at most.

## The text

You can use normal Markdown: headings, lists, task lists, tables, quotes, code, links and pictures.

- HTML in the file shows as text. It never runs.
- Links can go to `http`, `https`, `mailto`, or a file in the same library. Pictures must be in the same library.
- Pluteus does not format a file larger than 256 KB.
- A note with `[[double brackets]]` shows the brackets. They are not links.
- When you open the note as its own page, each heading has a link you can copy. With four or more headings, the page has a list of contents.

### The block at the top

A note can start with a block of facts, called front matter:

```markdown
---
title: The Example Band
years: 2000-
genres: [rock, folk]
tags:
  - band
status: draft
---
```

Pluteus uses two of these lines and does not show the block:

- `title` is the title of the page.
- `layout`, only in `about.md`, tells music apps where the artists are.

Write simple lines: `key: value`, `key: [a, b]`, or a list with `- item`. If Pluteus cannot read the block, it shows it as text. Other programs, such as Obsidian,
use the same kind of block.

| `layout` in `about.md` | Where the artists are |
|---|---|
| `artist/album` | One folder down |
| `letter/artist/album`, `country/artist/album` | Two folders down |
| `album` | Nowhere: it is a collection, and each album folder is its own artist |

The line counts for everything inside the folder, until an `about.md` further down says something else. See [Library layout](library-layout.md).

## Lists of albums

A note about a band can list its albums, one on each line:

```markdown
### Studio albums
- The First One (1981)
- The Second One (1982)
```

Pluteus compares each title with the names of the folders beside the note. It then shows **in library** or **missing** after the title. It ignores
capital letters, brackets, punctuation, a year at the start or end, and the difference between `&` and `and`.

This works under these headings: **Discography**, **Studio albums**, **Live albums**, **Compilations**, **EPs**, **Singles**, **Remixes**, **Soundtracks** and
**Releases**. A heading can also end in "(all)" or "(selected)".

Do not write "in this library" in the note yourself. Pluteus finds it each time you open the page.

## For programs that write notes

- Write UTF-8, with a front matter block that has `status: draft`. The word tells the reader that nobody has checked the text yet.
- Write a note only where there is none. Never replace one.
- List albums as plain `- Title (Year)` lines, with no `[[links]]` and no "in this library".
- Use the file name for the level, as in [Library layout](library-layout.md).
- Keep the text below 64 KB. The editor in Pluteus refuses more.
- `audience` (`kids` or `adult`) is reserved: it says who the folder is for.
- Other keys are allowed. Pluteus ignores them, and its editor saves the block exactly as it is in the box.

The Redactor apps add three keys: `generator` (the app and its version), `note-format` (the number of the format) and `body-sha` (a fingerprint of the
text). After a person edits the note, the fingerprint no longer matches. That is how these apps know that they must not replace it.

Pluteus has no search in notes, no list of tags, and no list of notes that link to a note. Those need an index, and Pluteus has none. It also does not look
up facts on the internet.
