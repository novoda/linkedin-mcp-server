# Experimental Lightpanda backend

Chromium remains the default. Lightpanda can return incomplete profile text even
when the call succeeds. Verify results before relying on them. Only profile reads
have been tried against a live account. Treat actions that change LinkedIn as unverified.

Both setups need an existing LinkedIn cookie export. Use the server's
`~/.linkedin-mcp/cookies.json` or a Playwright storage-state file such as
`~/.linkedin-mcp/session.json`. Keep this file outside the repo and private to
your account. It grants access to LinkedIn. Only use a trusted local browser.
Lightpanda reads cookies into a fresh context and never saves changes back.

## Native Linux or WSL

From the repository root, start [Lightpanda](https://github.com/lightpanda-io/browser)
in one terminal unless it is already running.

```bash
lightpanda serve --host 127.0.0.1 --port 9222
```

In another terminal run the MCP server.

```bash
BROWSER_ENGINE=lightpanda uv run -m linkedin_mcp_server --transport streamable-http
```

Connect your MCP client to `http://127.0.0.1:8000/mcp`. For stdio, launch the same
command with `--transport stdio` from the client. Set `LIGHTPANDA_CDP_URL` to use
another loopback WebSocket port. By default the server checks for `cookies.json`
beside the configured profile, then `session.json` if the first file is absent.
Set `LIGHTPANDA_COOKIE_FILE` to override the path.

## Docker Compose

Run from the checkout with Docker Compose v2. In WSL, enable Docker Desktop
integration for the distro. Choose one existing file readable by container UID
1000. The default is `$HOME/.linkedin-mcp/cookies.json`. If another server
uses port 8000, set `export LINKEDIN_MCP_HOST_PORT=8001` before starting
Compose and connect to `http://localhost:8001/mcp`. To enable the experimental
[Sales Navigator tools](sales-navigator.md), also set
`export SALES_NAVIGATOR_ENABLED=true`.

```bash
export LIGHTPANDA_COOKIE_FILE="$HOME/.linkedin-mcp/session.json"
export LINKEDIN_MCP_HTTP_TOKEN="$(openssl rand -hex 32)"
docker compose -f docker-compose.lightpanda.yml up --build -d
```

Use `http://localhost:8000/mcp` with the client header
`Authorization: Bearer <value of LINKEDIN_MCP_HTTP_TOKEN>`. The two containers
share a network namespace. Only MCP is published on host loopback. The cookie
file is mounted read-only in the MCP container. The browser runs separately.
Stop both with `docker compose -f docker-compose.lightpanda.yml down`.

## Check the session

Call `get_session_status` to check file presence, then `get_my_profile` to verify
authentication. The first browser call connects to Lightpanda. Subsequent calls
reuse the page until `close_session`, disconnect or server shutdown. The Chromium
idle timer, shared daemon, proxy flags and interactive login are unavailable here.

If authentication expires, refresh your export using Chromium. Call
`close_session` before retrying on native Linux. For a replaced bind-mounted
file, recreate the stack with `docker compose -f docker-compose.lightpanda.yml up -d --force-recreate`.
