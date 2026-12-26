# Opening Pluteus to the internet

You can reach Pluteus from outside your home through a proxy that adds HTTPS. This page uses [Caddy](https://caddyserver.com/), because it gets
the certificate by itself. A VPN such as Tailscale is another way, and it opens nothing to the internet.

> [!WARNING]
> Do these checks before you open a port on your router. Everyone on the internet can then try to log in.
>
> - Each user has a long password. The minimum of 8 characters is not enough.
> - `anonymous_user` is not set in `config.toml`.
> - Only ports 80 and 443 of Caddy are forwarded. Never forward port 8080 (Pluteus) or 8101 (the admin page).
>
> To close the server again, remove the port forwarding on your router.

## 1. Settings in Pluteus

Add these lines to `config.toml`, under `[server]`:

```toml
host = "127.0.0.1"            # only Caddy, on the same computer, can reach Pluteus. In Docker: "0.0.0.0"
trust_proxy = true            # believe what Caddy says about the visitor's address
cookie_secure = "always"      # send the login cookie over HTTPS only
```

Set `trust_proxy = true` only behind your own proxy. Without a proxy, a visitor can pretend to have another address.

> [!WARNING]
> Always set `trust_proxy = true` behind a proxy on the same computer. The status page (`/status`) needs no login on the computer itself. nginx, unless
> you tell it otherwise, does not say that a visitor came from outside. Without this setting, Pluteus can then take every visitor for you and show
> them your addresses, library names and the last lines of the log. With nginx, also pass the visitor's address and the host name on:
> `proxy_set_header Host $host;`, `proxy_set_header X-Forwarded-For $remote_addr;` and `proxy_set_header X-Forwarded-Proto $scheme;`.

With `host = "127.0.0.1"`, the devices in your home also use the public address.

1. Check the file: `pluteus check-config --config config.toml`
2. Restart Pluteus.

## 2. Settings in Caddy

Ports 80 and 443 must reach the computer with Caddy, and the name must point to your public address.

**A name of its own** (recommended):

```caddyfile
books.example.org {
    reverse_proxy 127.0.0.1:8080
}
```

**A path on a name that you already use:**

```caddyfile
example.org {
    handle_path /library/* {
        reverse_proxy 127.0.0.1:8080
    }
}
```

For a path, also set `base_path = "/library"` in Pluteus.

Caddy has no size limit for uploads of its own. If your Caddyfile has a limit, raise it:

```caddyfile
books.example.org {
    request_body {
        max_size 5GB
    }
    reverse_proxy 127.0.0.1:8080
}
```

## 3. Check it

1. Open `https://books.example.org/healthz` from a phone on mobile data. It shows `ok`, and the browser shows a valid certificate.
2. Open `http://<your public address>:8080/` from the same phone. It must **not** open.
3. Open `http://<your public address>:8101/`. It must **not** open.
4. Sign in on `https://books.example.org/`.

## Pluteus in Docker

Keep `host = "0.0.0.0"` in `config.toml`, and choose one of these:

- **Caddy on the same computer, not in Docker:** publish the port on this computer only: `"127.0.0.1:8080:8080"`.
- **Caddy in the same Docker network:** publish no port, and use `reverse_proxy pluteus:8080`.
- **Caddy in Docker Desktop, with other apps:** see the next part.

## Caddy in Docker Desktop, with other apps

One Caddy container can serve many apps under one name. Add Pluteus as a path, above the part that catches everything else:

```caddyfile
	handle /pluteus {
		redir /pluteus/ 301
	}
	handle /pluteus/* {
		reverse_proxy host.docker.internal:8100
	}
```

The settings of a Pluteus that runs outside Docker on the same computer:

```toml
host = "0.0.0.0"              # the Caddy container reaches the computer through host.docker.internal
port = 8100
base_path = "/pluteus"
trust_proxy = true
cookie_secure = "always"
```

If Pluteus also runs in Docker, publish `"8100:8080"` and keep `port = 8080`.

> [!WARNING]
> Do not forward port 8100 on your router. Allow it in Windows Firewall for private networks only. Other people must reach Pluteus only through
> Caddy, because port 8100 has no HTTPS.

Check the Caddyfile and load it:

```bash
docker exec caddy caddy validate --config /etc/caddy/Caddyfile
docker exec caddy caddy reload --config /etc/caddy/Caddyfile
```

The address is then `https://your-host/pluteus/`.

## How Pluteus protects the login

- After 5 wrong passwords, a user name is [locked](users-and-access.md#when-a-login-is-locked). Each new lock takes longer.
- Too many wrong passwords from one address also stop that address. This does not work when a proxy hides the real addresses, as Docker Desktop
  does. Then only the user names are locked.
- The library is read only, apart from [notes](admin-page.md#when-pluteus-writes-to-a-library). Uploads go to a separate folder.

[Security](../SECURITY.md) tells you more, and how to report a problem.

## If something fails

| What you see | What to do |
|---|---|
| A login or an upload answers 403 | The proxy changed the host name. Set `allowed_hosts = ["books.example.org"]` and restart. |
| You are signed out again at once | Check that the address starts with `https://`. With `cookie_secure = "always"`, plain HTTP cannot keep a login. |
| The page does not open from outside | Check the port forwarding for 80 and 443, and that the name points to your address. |
| Pages open, but large uploads stop | Look for a size or time limit in Caddy, the router, or another proxy in front. |

[Testing HTTPS and sharing on a phone](https-and-phone-test.md) has more checks.
