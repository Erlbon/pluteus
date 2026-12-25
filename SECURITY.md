# Security

## Report a problem

> [!WARNING]
> Do not report a security problem in a public issue. Other people can then use the problem before there is a fix.

1. Open the [Security tab](https://github.com/Erlbon/pluteus/security) of the repository on GitHub.
2. Select **Report a vulnerability**. Only the maintainer sees your report.
3. Write the version. You find it on the **Status** tab of the admin page.
4. Write how you run Pluteus: Docker, Python or a download, and with which proxy.
5. Write the steps that show the problem.

Only the latest release gets fixes. With `update_check = true`, the admin page shows a red notice when your version has a known problem.

## Before you open Pluteus to the internet

> [!WARNING]
> Pluteus itself uses plain HTTP. Put a proxy with HTTPS in front of it first, or other people can read the passwords on the way. Never forward the port of
> Pluteus (8080) or of the admin page (8101) on your router.

[Opening Pluteus to the internet](https://github.com/Erlbon/pluteus/blob/main/docs/internet.md) has the steps.

## What Pluteus protects

- **Your libraries:** Pluteus only reads them. The one exception is the [shared notes](https://github.com/Erlbon/pluteus/blob/main/docs/admin-page.md#when-pluteus-writes-to-a-library)
  that you switch on with `notes = "edit"`.
- **Logins:** `config.toml` holds only a hash of each password. After 5 wrong passwords, Pluteus locks the user name for some time.
- **Folders:** a user sees only the folders you chose. A closed folder looks as if it does not exist.
- **Files with programs in them:** an HTML file or a script from your library never runs in the browser as a part of the site.
- **Uploads:** each user has a separate folder. Nothing goes into a library.

## What you must protect

> [!WARNING]
> Keep the settings folder, the data folder and all copies of them private. A person who has them can open your users' data.

| File | What it holds |
|---|---|
| `config.toml` and `config.toml.bak` | The users, the password hashes, and `relay_key` if you set one |
| `state.sqlite3` and `backups` in the data folder | The app keys as plain text, reading positions, and sessions |
| `relay.key` in the data folder | The key for the stored logins of streams and for linked servers |

- **App keys** are plain text because music apps and KOReader need that. An app with a key can only read the libraries. If a copy of the data folder gets into
  the wrong hands, revoke the keys on the admin page.
- **An address with an app key** (`/k/<key>/opds` or `/kobo/<key>`) is as secret as a password. A proxy can write it to its log.
- **`anonymous_user`** lets everyone in without a password. Use it only on your home network. All people who use it share the same reading positions and
  lists.
- **The stream relay** connects to other servers for your users. It is off by default. Pluteus refuses addresses on your own network, except those in
  `relay_allow`. Users can then reach these servers through Pluteus.
- **Casting** is for your home network. A TV gets an address that opens one file for twelve hours, without a login.
- **An invite** for a linked server works once, for ten minutes. Give it only to the administrator of the other server.
- **A linked server's folders** show only to the users you tick for it on the admin Users tab (nobody at first). Everyone you tick reads as one guest of the
  other server, so tick people you would give that guest's folders to. Adult folders go only to users with the adult right on this server.
- **A trusted link** is for servers you run yourself, and works only when both sides are marked. The reading server then says which of its users is reading, and the
  sharing server answers as its user of the same name, limited by the link as well. Administrators read as ordinary users. The reading server also sends that user's
  reading place in a book to the sharing server, which keeps it under that name: the one thing a link key may write. A stolen key then lets a thief name any
  user of the sharing server, read what that user may read and spoil that user's place in a book. Revoke the key, and give a trusted link only what you would give its guest anyway.
- **Importing users** over a trusted link copies users, with their **password hashes**, from the sharing server to the reading one. It works only for ten minutes after an
  administrator of the sharing server has opened a copy by hand, and never for a link that is not marked as your own. While it is open, a stolen key could read every user's
  hash and guess the passwords offline. Open it only for a server you run yourself, and only when you are about to import.

For the technical details, read [How Pluteus protects the server](https://github.com/Erlbon/pluteus/blob/main/docs/security-design.md).
