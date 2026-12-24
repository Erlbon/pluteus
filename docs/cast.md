# Casting to TVs and Chromecasts

Pluteus can play music and video from the library on a TV or Chromecast in your home network. Casting is off by default.

> [!NOTE]
> Casting is not finished. The web pages have no button for it yet: you start playback with the commands below. It has not been tried with a real
> Chromecast or TV.

It works with Google Cast: Chromecast, Google TV, and Android TV with Chromecast built in. It does not work with AirPlay, Roku or Miracast.

## How it works

Pluteus sends the TV an address, and the TV fetches the file from Pluteus itself. So Pluteus must reach the TV, and the TV must reach Pluteus.

> [!WARNING]
> Use casting only in a home network that you trust. The address that the TV gets opens one file for twelve hours, without a login. To stop it, set
> `cast = false` and restart.

## Set it up

### 1. Find the address of the TV

Look in the network settings of the TV, or in the list of devices in your router. Give the TV a fixed address in the router, so that it does not change.

### 2. Install the library for Google Cast

- **Python:** run `pip install pychromecast` in the environment of Pluteus.
- **Docker:** add this line to the `Dockerfile`, above the line `USER pluteus`, and build the image again:

  ```dockerfile
  RUN pip install --no-cache-dir "pychromecast>=14"
  ```

The downloaded programs for Windows and Linux cannot use casting, because you cannot add the library to them.

### 3. Change config.toml

```toml
[server]
cast = true
cast_media_base = "http://192.168.1.10:8080"    # how the TV reaches Pluteus

[[cast_devices]]
name = "Living room"
address = "192.168.1.50"
# users = ["maria"]      # who can cast here; leave it out for every signed-in user
```

- **`cast_media_base`** is the address of this computer in your home network, and the port of Pluteus. In Docker, use the port that Docker publishes. Do not use
  the public name of your server: it often does not work from inside your network.
- **The firewall** must let the TV reach that port.
- **Only listed devices** work. Pluteus does not search for devices.

### 4. Restart Pluteus

The **Status** tab of the admin page shows casting under **Services**, with the number of devices. If a TV is off, Pluteus tries again every 30 seconds.

### 5. Try it

These commands list the devices, play a song, and pause it. `curl` asks for your password:

```bash
curl -u maria http://192.168.1.10:8080/api/cast
curl -u maria -H "Origin: http://192.168.1.10:8080" -H "Content-Type: application/json" \
     -d '{"device":"Living room","root":"music","path":"Artist/Album/01 Song.mp3"}' http://192.168.1.10:8080/api/cast/play
curl -u maria -H "Origin: http://192.168.1.10:8080" -H "Content-Type: application/json" \
     -d '{"device":"Living room","op":"pause"}' http://192.168.1.10:8080/api/cast/control
```

`op` can be `pause`, `resume`, `stop`, `seek` (with `value` in seconds) or `volume` (with `value` from 0 to 100). For each device, `/api/cast` shows `state`, `position`,
`duration`, `volume` and `title`. If a device does not answer, `error` tells you why.

If a command works but nothing plays, check the firewall first, and then `cast_media_base`.

## What plays

- **Music:** MP3, AAC, M4A, FLAC, Ogg, Opus and WAV.
- **Video:** MP4 (H.264) and WebM.

Pluteus refuses other types, such as MKV and MOV, and tells you so. It does not convert files.

## Who can cast

Every signed-in user can cast. With `users = [...]` you limit a device to some users. The shared user of `anonymous_user` cannot cast.

What is planned for casting is in [Developing Pluteus](DEVELOPING.md#not-done-yet).
