# Running Pluteus in Docker or from source

For the Windows installer and the downloaded programs, see [installing.md](installing.md). This page is for Docker, for Python, and for starting
Pluteus at boot.

| | Docker | Python |
|---|---|---|
| Good when | The computer already runs other things in Docker | You want few moving parts, or Docker opens your folders too slowly |
| Needs | Docker (Docker Desktop on Windows) | Python 3.11 or later |
| Can read | Only the folders you mount | Everything that its account can read |

The settings file is the same. Only the paths in it are different.

## Docker

### Set it up

1. Download the source: `git clone https://github.com/Erlbon/pluteus`
2. Go to the folder: `cd pluteus`
3. Copy `docker-compose.example.yml` to `docker-compose.yml`.
4. Make a folder with the name `config`.
5. In that folder, make a file `config.toml` with this text:

   ```toml
   [server]
   host = "0.0.0.0"
   port = 8080
   data_dir = "/data"
   # uploads_dir = "/uploads"    # personal upload folders, see uploads.md
   # trust_proxy = true          # only behind your own proxy, such as Caddy
   # cookie_secure = "always"    # only behind a proxy with HTTPS

   [[roots]]
   name = "books"
   path = "/library/books"
   ```

6. In `docker-compose.yml`, change `/path/to/books` to the folder with your books. Remove the lines that you do not need.
7. Make the first user, with the admin right:

   ```bash
   docker compose run --rm pluteus python -m pluteus user add NAME --config /config/config.toml --all-roots --admin
   ```

8. Start Pluteus: `docker compose up -d --build`
9. Open `http://localhost:8080/`.

If you start from `config.example.toml` instead, it already has the users `alice` and `guest`. See [Python](#python) for what to change.

### The volumes

| Volume | What it holds |
|---|---|
| `/config` | `config.toml`. Mount the folder, not the single file, because Pluteus replaces the file when it saves. |
| `/data` | Logins, reading positions and backups. The example uses a volume with the name `pluteus-data`. |
| `/library/...` | Your libraries. Keep `:ro` at the end: the container then cannot change them. |
| `/uploads` | The upload folders, if you use them. Keep this folder separate from the libraries. |

> [!WARNING]
> Do not use `docker compose down -v`. The `-v` deletes the volume `pluteus-data`, with all logins, reading positions, app keys and daily backups. To
> stop Pluteus and keep the data, use `docker compose down`.

[Shared notes](admin-page.md#when-pluteus-writes-to-a-library) need a library without `:ro`.

On a Linux computer, the container runs as user 10001. Give it the folders that it writes to:

```bash
sudo chown -R 10001 config uploads
```

On Docker Desktop for Windows this is not necessary.

### The port

- **For your home network:** `"8080:8080"`.
- **Behind a proxy:** see [Opening Pluteus to the internet](internet.md#pluteus-in-docker).
- **For the admin page:** see [The admin page](admin-page.md#open-it). Publish it on the LAN address only.

### Update

1. Get the new source: `git pull`
2. Build it and start it: `docker compose up -d --build`

The data stays, because it is in the volume. The image is built from fixed versions of Python and its packages. So a new build of the same source brings no security fixes:
those come with a new version of Pluteus.

## Python

```powershell
git clone https://github.com/Erlbon/pluteus C:\pluteus
cd C:\pluteus
python -m venv .venv
.\.venv\Scripts\python -m pip install .
copy config.example.toml config.toml
```

On Linux and macOS, use `python3`, `.venv/bin/python`, `cp` and forward slashes.

The example file has two users, `alice` and `guest`, without a real password.

1. Open `config.toml`. Set your own folders under `[[roots]]`, and set `data_dir`.
2. Give the user `alice` a password and the admin right:
   `.\.venv\Scripts\python -m pluteus user set alice --password --admin --config config.toml`
3. Remove the user `guest`: `.\.venv\Scripts\python -m pluteus user remove guest --config config.toml`
4. Check the file: `.\.venv\Scripts\python -m pluteus check-config --config config.toml`
5. Start Pluteus: `.\.venv\Scripts\python -m pluteus serve --config config.toml`
6. Open `http://localhost:8080/`.

To use your own name in place of `alice`, change the `name` line in the file before step 2.

With `host = "127.0.0.1"`, only this computer can open Pluteus. For your home network, set `host = "0.0.0.0"`.

To update: `git pull`, then `.\.venv\Scripts\python -m pip install .`, and restart.

## Start Pluteus automatically

### Windows, when you log on

Use the [installer](installing.md#windows-the-installer). Pluteus then runs as you, so it can read network shares and mapped drives.

### Windows, at boot

The script `tools\install-task.ps1` makes a task in Task Scheduler. It uses the Python installation from above.

> [!WARNING]
> The script gives the Windows account LOCAL SERVICE rights to your folders: to change the config, data and upload folders, and to read the libraries. It also
> replaces an existing task with the same name. `-Remove` removes the task but not these rights. To remove the rights, run
> `icacls <folder> /remove *S-1-5-19` for each folder. With `-NoGrant` the script changes no rights.

1. Put `config.toml` in a folder of its own, for example `C:\ProgramData\pluteus`.
2. Open PowerShell as administrator, in the folder `C:\pluteus`.
3. Run `.\tools\install-task.ps1 -Config C:\ProgramData\pluteus\config.toml -Start`

Other ways to use the script:

```powershell
.\tools\install-task.ps1 -Config C:\pluteus\config.toml -AtLogon -Start    # when you log on, as you; no administrator needed
.\tools\install-task.ps1 -Remove                                            # stop and remove the task
Stop-ScheduledTask -TaskName pluteus                                        # stop the server
Start-ScheduledTask -TaskName pluteus                                       # start it again
```

- **Network shares:** LOCAL SERVICE cannot read `\\server\share`, and no task can see a mapped drive such as `Z:`. For those, use `-AtLogon` and the
  `\\server\share` path, or the installer.
- **After a crash:** the task starts the server again after 10 seconds. If it stops again quickly, the wait gets longer, up to 5 minutes.
- **The log** is `pluteus-service.log` beside `config.toml`. When it is larger than 10 MB at a start, Pluteus renames it to end in `.1` and
  starts a new one. It keeps one old log.
- **A missing library** does not stop the server. Its pages work when the folder is back.

The start at logon was tested on Windows 11. The start at boot has not been tested yet.

> [!WARNING]
> Do not use `-AsSystem` unless nothing else can read your libraries. The server then runs with full rights over the computer, and it opens files from other
> people. To undo it, run the script again without `-AsSystem`.

### Linux, at boot

The Linux download holds a systemd unit, `pluteus.service`. These steps use the downloaded program:

1. Copy the program to `/opt/pluteus/pluteus`.
2. Make the account: `sudo useradd --system --no-create-home pluteus`
3. Make the folders: `sudo mkdir -p /var/lib/pluteus /etc/pluteus`
4. Write `/etc/pluteus/config.toml`, with `data_dir = "/var/lib/pluteus"`.
5. Give the folders to the account: `sudo chown -R pluteus: /var/lib/pluteus /etc/pluteus`
6. Close the config folder for others: `sudo chmod 750 /etc/pluteus`
7. Copy the unit: `sudo cp pluteus.service /etc/systemd/system/`
8. Start it: `sudo systemctl daemon-reload && sudo systemctl enable --now pluteus`

The server can write only in these two folders. For uploads, put `uploads_dir` below `/var/lib/pluteus`, or add its folder to `ReadWritePaths` in the unit.

The unit has not been tested on a running system yet.

## Move between Docker and Python

> [!WARNING]
> Stop Pluteus before you copy the data folder. A copy made while the server runs can be damaged. Keep the old folder until the new server works.

1. Stop Pluteus.
2. Copy `config.toml` to its new place.
3. Change the paths in it to the paths on the new side.
4. Copy the whole data folder (`data_dir`).
5. Start Pluteus on the new side, and check your users and reading positions.
