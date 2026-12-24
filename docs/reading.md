# Reading in the browser

Open a folder and select **Read** beside a book, a comic or a PDF. Pluteus saves your place on the server, so you can continue on another device.

## Your place, favourites and lists

- **Pick up where you left off** on the home page shows the books, songs and videos that you have not finished, also the books of a linked server. The **x** takes one off the list.
  Pluteus keeps its position, and the entry comes back when you open the file again.
- The **star** beside a file or folder puts it in **Favourites**.
- The **+** puts it on your **Read next** list. You can change the order with the arrows. A book that you finish leaves the list by itself.

Both lists are also in [reader apps](apps.md). Each user has their own lists and positions.

## Turn pages

The EPUB, comic, PDF and picture readers work the same way:

| You use | Next page | Previous page |
|---|---|---|
| Touch | Tap the lower part of the page, or swipe | Tap the upper third |
| Keys | Right arrow, Page Down, Space | Left arrow, Page Up |
| Mouse wheel | Down | Up |

To turn pages with taps on the left and right side, change **Readers: a tap on the page turns it** in **Settings**.

## EPUB books

Use the buttons in the bar for the contents, the text settings, full screen, and dark or light colours.

- **Font and line spacing** are those of the book. You can choose others in the reading settings.
- **One page** in the middle of the screen is the default. On a wide screen you can choose two pages.
- **Scrolling** is a choice too. A tap then does nothing, and Ctrl and the mouse wheel change the zoom of the browser.
- On a touch screen you cannot select text, so that a tap always turns the page. With a mouse you can.

## Comics

Pluteus opens CBZ, CBR, CB7 and CBT files, one page at a time.

- **Zoom:** use the zoom button, the keys `+`, `-`, `0` and `F`, or Ctrl and the mouse wheel. The sizes go from the whole page to 300 %.
- **Large pages:** drag to move the page. The mouse wheel first scrolls the page, and then turns it.
- **Jump:** select a point on the progress bar. Home and End go to the first and last page.

CBR and CB7 need the tool `bsdtar`. Windows 10 and later and the Docker image have it. On Debian and Ubuntu, install `libarchive-tools`. The
**Status** tab of the admin page shows if Pluteus found it.

These comics do not open:

- files with a password, files in several parts, and very old RAR files;
- CBR and CB7 files in an upload folder. This is for safety. You can download them.

The reader has no double pages, no right-to-left order and no endless scrolling.

## PDF

The page shows while the rest of the file is still loading. You can fit the page or its width, zoom, invert the colours for the night, and jump to a page.

## Other files

| File | What you see |
|---|---|
| Pictures (JPG, PNG, GIF, WebP, AVIF, BMP, ICO, SVG) | The picture, with the other pictures of the folder as next and previous |
| Markdown (`.md`) | A formatted page, up to 256 KB. **Source** shows the text. Pictures from other sites do not load. |
| Tables (`.csv`, `.tsv`) | A table, up to 5000 rows and 100 columns. Select a column header to sort, or type in the filter. |
| Word, OpenDocument text, RTF, PowerPoint | The words, headings, lists and tables. Pictures and page layout do not show. |
| Excel, OpenDocument spreadsheets | The values of each sheet as a table. Charts do not show. |
| ZIP | A list of the files inside, up to 2000. You can view text and pictures and download each file. |
| Text, code and logs | The text, up to `text_view_kb` KB (1024 is the default) |
| Other files | The type, size and date, with **Download** and **View as text** |

Office files larger than 64 MB, damaged files and files with a password show a page with facts instead. Pluteus never changes a file when you view it.

For music and video, see [Music](music.md) and [Video](video.md).

To show only books and comics, set `show_all_files = false` in `config.toml` and restart. Reader apps always see only books and comics.

## Folders

- You can sort a folder by name, type, size or date.
- Numbers sort as numbers: `3.9` comes before `3.10`.
- A number at the start of a folder name, such as `3.23 - `, does not show. The setting `display_strip` changes this.
- For an EPUB, the list shows the title, authors, series, language and year from inside the book.
- A `folder.jpg`, `cover.jpg` or `front.jpg` in a folder shows at the top of its page.

### Covers

A folder can show covers instead of a list. This is off until an administrator switches it on:

1. Set `thumbnails = true` under `[server]` in `config.toml`.
2. Restart Pluteus.

Then use the **List** / **Covers** switch above a folder, or set **Folders are shown as** in **Settings**. Reader apps then show covers too. Pluteus makes the
small pictures when you first open a folder, and keeps them in the data folder.

## Themes and other settings

In **Settings** you choose a theme, the file icons, and how folders show. Administrators can add their own themes: folders of CSS in `themes_dir`.
