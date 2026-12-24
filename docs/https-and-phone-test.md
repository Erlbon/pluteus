# Testing HTTPS and sharing on a phone

This page is for testers. It checks a server behind HTTPS, and the entry of Pluteus in the Share menu of Android. To set up HTTPS, first read
[Opening Pluteus to the internet](internet.md).

## The phone test (Android, Chrome)

You need a phone, a Pluteus user with an upload folder, and a photo or a PDF on the phone. Do the steps in order. Note the first step that
fails.

1. **Open and sign in.** Open `https://books.example.org` in Chrome and sign in. The list of libraries includes **uploads**.
2. **Upload a photo.** Open **uploads**, choose a photo and tap **Upload**. The page shows "Uploaded 1 file." and the file is in the list.
3. **Upload a large file.** Use 100 MB or more, on mobile data. This tests Caddy, the router and the connection.
4. **Install the app.** In the menu of Chrome, tap **Install app**, or **Add to Home screen** and then **Install**. Note what the menu offers.
5. **Open the app** from the home screen. It opens without the address bar, and you are still signed in.
6. **Share a file.** In another app, select a photo or a PDF and tap **Share**. Look for Pluteus in the list and tap it. Pluteus opens **uploads** with the message
   "Uploaded 1 file."
7. **Share two files at once**, and a file with spaces or an accented letter in its name. All of them arrive.

If Chrome offers only **Add shortcut** in step 4, it does not accept Pluteus as an app. Stop there. A small service worker may then be necessary; Pluteus has none, to
stay light.

The entry in the Share menu can take a minute after the installation. Sometimes it shows only after you open the Share menu once.

## If something fails

| What you see | Probable cause | What to do |
|---|---|---|
| The large upload fails on mobile data but works on Wi-Fi | The router, the provider, or a limit in Caddy | Note the file size and where it stopped |
| 403 "Cross-site request refused" when you share | The share did not send the headers that the server checks | Copy the line from the log |
| The share opens the sign-in page | The phone did not send the login cookie | Copy the line from the log before you try again |
| Pluteus is not in the Share menu | It is not installed as an app, or the phone uses old data | Remove the app, clear the site data in Chrome, and install it again. Look at `chrome://webapks`. |
| You are signed out again at once | `cookie_secure = "always"` with a page over HTTP, or `trust_proxy` is off | Check that the address starts with `https://` |

## Reading the logs

For each request that Pluteus refuses as cross-site, it writes one line with the three headers that decided it. The line never holds cookies or
passwords:

```
refused POST /share as cross-site: origin=None host='books.example.org' sec-fetch-site='cross-site'
```

- **Python:** look at the terminal where `pluteus serve` runs.
- **Docker:** `docker compose logs -f pluteus`
- **Tray program:** select **Show the log** in the tray menu.
- **Caddy:** `journalctl -u caddy`, or its log file. It shows the status code of each request, if you switched its access log on.

[Open an issue](https://github.com/Erlbon/pluteus/issues) with that line, the version of Chrome, and the number of the step that failed. Replace the name of
your server first.

## Testing without a public name

You can try the Share menu without HTTPS on one phone.

> [!WARNING]
> Use this only for a test. It makes nothing safer: the password goes over the network without protection. To undo it, open `chrome://flags` again and
> select **Disabled**.

1. In `config.toml`, keep `cookie_secure = "auto"`.
2. In Chrome on the phone, open `chrome://flags`.
3. Search for **Insecure origins treated as secure** and switch it on.
4. Add `http://192.168.x.x:8080`, with the address of the computer that runs Pluteus.
5. Tap **Relaunch**.
6. Continue at step 4 of the phone test, with that address.
