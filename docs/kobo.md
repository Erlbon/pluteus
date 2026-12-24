# Kobo and KOReader

There are three ways to use Pluteus on an e-reader:

| Way | For | Your place in the book |
|---|---|---|
| [The e-reader page](#the-e-reader-page) | Every e-reader with a web browser. No cable. | Not saved |
| [Kobo sync](#kobo-sync) | A Kobo with its normal software | Saved, for Kobo devices |
| [KOReader](#koreader) | E-readers and phones with KOReader | Saved, for KOReader devices |

The places are separate from those of the web site. Kobo sync and KOReader sync have not been tried on a real device yet.

## The e-reader page

The address `/e` shows your library as simple pages for the slow web browser of an e-reader. It is always on.

1. On a Kobo, open **Settings**, **Beta features**, **Web browser**.
2. Open the address of your Pluteus, with `/e` at the end.
3. Sign in. You do this once.
4. Tap a book. The Kobo downloads it into its library.

The page shows the books you have not finished, your **Read next** list, and then the libraries.

## Kobo sync

With Kobo sync, the books on your **Read next** list show in the library of the Kobo. Their covers, titles and series come along.

> [!WARNING]
> The Kobo address holds your app key, so keep it private. A person with the address can read your books. To stop it, revoke the key on the
> admin page.

An administrator does this once:

1. Set `kobo = true` under `[server]` in `config.toml`. Behind a proxy, also set `trust_proxy = true`.
2. Restart Pluteus.
3. [Make an app key](users-and-access.md#app-keys) for the user.

> [!WARNING]
> Copy the file `Kobo eReader.conf` to your computer before you change it. While the Kobo uses Pluteus, it does not sync with the Kobo store: no
> purchases, wishlist or account. To go back, put the old `api_endpoint` line in the file again.

Then set up the Kobo:

1. Connect the Kobo to a computer with a USB cable.
2. Open the file `.kobo/Kobo/Kobo eReader.conf`. The folder `.kobo` is hidden.
3. Find the line `api_endpoint=https://storeapi.kobo.com` under `[OneStoreServices]`.
4. Change it to `api_endpoint=https://<your Pluteus address>/kobo/<app key>`.
5. Save the file and eject the Kobo.
6. On the web site, put a book on your **Read next** list with the **+**.
7. Tap **Sync** on the Kobo.

At home the address can also be `http://<address of the server>:8080/kobo/<app key>`.

What it syncs:

- The EPUB books on the list, and the EPUB books directly in a folder on the list. The limit is 100 books for a folder and 500 in all.
- A `.kepub.epub` file opens in the faster Kobo reader. Other EPUB files open as normal EPUB.
- The place in each book. A second Kobo, or the same Kobo after a reset, continues there.

> [!NOTE]
> A book that you take off the list also leaves the Kobo at the next sync. The file in your library stays. If you delete a book on the Kobo, it stays
> away until you put it on the list again.

## KOReader

KOReader can do two things with Pluteus: download books, and keep your place on all KOReader devices.

**Download books:** add an OPDS catalogue with the address `http://<address of the server>:8080/opds`. See [Apps](apps.md).

**Keep your place:** an administrator sets `kosync = true` under `[server]`, restarts Pluteus, and makes an app key for you. Then, in KOReader:

1. Open **Tools**, **Progress sync**, **Custom sync server**.
2. Type the address of your Pluteus with `/kosync` at the end.
3. Select **Login**. Type your user name, and the app key as the password.

KOReader recognises a book by its content. The same file must be on both devices.
