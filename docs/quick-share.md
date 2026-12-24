# Quick share

Quick share shows a folder on your network with one command. It needs no settings file and no users.

> [!WARNING]
> Use `--private` on a network that you share with other people. Without it, every person on the network can open and download all the files
> in the folder. Press Ctrl+C to stop the share.

```powershell
pluteus share D:\Photos                 # everyone on this network can read
pluteus share D:\Photos --private       # only people with the QR code or the link
pluteus share D:\Photos --upload        # guests can also upload (this includes --private)
```

From the source code, write `python -m pluteus share` instead of `pluteus share`.

The command shows the address and a **QR code**. Scan the code with a phone on the same Wi-Fi. Press Ctrl+C to stop.

- You can give more than one folder. With no folder, Pluteus shares the folder that you are in.
- Pluteus only reads the shared folders.
- The QR code of a private share carries an access link. Each person who has the link can use it, until the share stops.
- With `--upload`, the files go to `Pluteus uploads` in your user folder. To use another folder, write `--upload DIR`.
- The upload folder and the shared folder must be separate folders.
- The session data is in a temporary folder. Pluteus deletes that folder when the share stops. The uploaded files stay.

| Option | What it does |
|---|---|
| `--port N` | The first port to try. The default is 8080. |
| `--address IP` | The address to show, if the computer has more than one and the first is wrong |
| `--host IP` | The address to listen on. The default is every network connection. |
| `--no-qr` | Shows no QR code |

For a permanent library with users, see [Installing](installing.md).
