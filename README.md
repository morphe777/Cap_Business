# Cap Business

A small personal web app that displays HTML pages written by an AI and keeps every version of them.

- Claude writes the pages over MCP; the screen follows without a restart.
- Every change is a version. One button goes back, even when the current page is broken.
- Checked milestones and KPI values are stored apart from the pages: going back never changes them.
- Pages are treated as untrusted code: isolated frame, no network, no access to the app.
- No AI inside: no chat, no key, no call to a model. The interface is in French.

For one user, on a private network, behind an HTTPS reverse proxy. Do not expose it to the internet.

## Deployment

Image: `morphe777/cap-business` (linux/amd64). Example stack: [`install/docker-compose.yml`](install/docker-compose.yml).

1. Create the data folder on the host, owned by the user of the container (`1000:1000` by default, `CAP_USER` to change it). If Docker creates it, it belongs to root and the app refuses to start.

   ```sh
   mkdir -p data && sudo chown 1000:1000 data
   ```

2. Set the variables, then `docker compose up -d`.

   | Variable | Meaning |
   |---|---|
   | `CAP_PASSWORD` | Password of the web interface, at least 12 characters |
   | `CAP_MCP_TOKEN` | Token of the MCP server, at least 32 characters: `openssl rand -hex 32` |
   | `CAP_DATA` | Data folder on the host, `./data` by default |
   | `CAP_USER` | `UID:GID` owning that folder, `1000:1000` by default |
   | `CAP_HOST_PORT` | Port on the host, `4660` by default |

3. In the reverse proxy, forward an HTTPS host to that port. No WebSocket is needed. HTTPS matters: it protects the session cookie, and lets the browser give each page its own process.

The MCP server is at `/mcp`, with the header `Authorization: Bearer <CAP_MCP_TOKEN>`.

## Update

The version of the image is fixed in the compose file. Change it, then:

```sh
docker compose pull && docker compose up -d
```

To go back, put the previous version back. Pages, history and data are never touched by an update. Only one container may use a data folder: a second one refuses to start.

## Data, backup, restore

Everything is in `/data`, nothing else is written.

| Path | Content |
|---|---|
| `pages/` | The pages and their local Git repository, history included. It has no remote |
| `donnees.json` | Current values: milestones, KPIs |
| `journal-donnees.jsonl` | Every change of a value: date, key, before, after, author |

The history is inside the folder, so it does not replace a backup. Back up the whole folder, hidden files included, with the container stopped for a few seconds:

```sh
docker compose stop
tar -czf cap-business-$(date +%F).tar.gz data
docker compose start
```

To restore: stop the container, move the current folder aside, extract the archive in its place, start.

```sh
docker compose stop
mv data data.old
tar -xzf cap-business-2027-01-31.tar.gz
docker compose start
```

## Development

Python 3.12, [uv](https://docs.astral.sh/uv/) and Git are needed.

```sh
cp .env.example .env          # then set the two secrets
mkdir -p data/dev
uv run --env-file .env python -m cap_business
```

- Checks: `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest`
- Browser tests need Chromium once: `uv run playwright install chromium-headless-shell`
- Release: `install/build-and-push.sh`, from a clean commit tagged with the version. It tries the image (container removed, then created again from another image) before pushing it.

## License

MIT
