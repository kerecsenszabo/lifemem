# Deploying Lifemem & using it from mobile clients

## v0.1: local stdio only

In v0.1, Lifemem runs as a local **stdio** MCP server. That works for desktop clients that can launch a local process:

| Client | How it reaches Lifemem |
|---|---|
| OpenCode, Claude Desktop, Claude Code, Codex CLI, Cursor | client spawns `lifemem serve` locally |
| claude.ai (web + mobile), Claude Desktop remote connectors | Anthropic's cloud connects to a **remote HTTPS** MCP server — not available in v0.1 |
| ChatGPT (web + iOS) connected apps / custom connectors | OpenAI's cloud connects to a **remote HTTPS** MCP server — not available in v0.1 |

Your iPhone's ChatGPT app cannot reach a server on your Mac: the tool call originates from OpenAI's infrastructure, not from the phone. So "Lifemem on my iPhone" means **remote mode** (v0.4), not a local network trick.

## v0.4 roadmap: remote mode

Planned scope (not built yet — this page records the design):

- `lifemem serve --transport http --host 0.0.0.0 --port 8765` speaking MCP Streamable HTTP. The core (`memory.py`, SQLite) is transport-agnostic and unchanged.
- **Mandatory auth** for any non-loopback bind. The server refuses to start on a public interface without it.
  - OAuth 2.1 (dynamic client registration / client ID metadata documents) for claude.ai and ChatGPT custom connectors.
  - Bearer token (`LIFEMEM_AUTH_TOKEN`) as the simple self-hosted option; Claude's connector supports API-key sign-in.
- **HTTPS on port 443** via a reverse proxy (Caddy or similar) with automatic certificates.
- **Remote sensitivity filtering**: `health` and `private` records are hidden over the network unless the token/scope explicitly allows them. Local stdio sees everything.
- Rate limiting and minimal local request logs (no payload logging).
- Deploy assets: `Dockerfile`, `docker-compose.yml` + Caddy, `fly.toml` / `render.yaml` samples, systemd unit.

### Hosting options

1. **Small always-on host — recommended for iPhone ChatGPT.** Run the Lifemem container on a ~€5/month VPS or a free-tier PaaS (Fly.io, Render, Railway) behind Caddy with TLS. Works anywhere, whether or not your workstation is on. The store lives on that host: use an EU region for health data, an encrypted disk and encrypted backups (`lifemem export` on a schedule).
2. **Tunnel from your workstation.** Cloudflare Tunnel, Tailscale Funnel, or OpenAI's Secure MCP Tunnel (`openai/tunnel-client`, built for private/local MCP servers used with OpenAI products) expose the local server at an HTTPS URL. No extra host and data stays home — but only while the Mac is awake and online, and free tunnels may change URLs.
3. **Hybrid sync** (later): local canonical store plus a remote replica via encrypted snapshots. Not needed for a single user if option 1 is canonical.

### Client setup once remote mode exists

- **claude.ai / Claude mobile:** add a custom connector with the HTTPS URL; choose OAuth or API-key sign-in.
- **ChatGPT (incl. iOS):** add a custom connector / connected app pointing at the HTTPS URL with OAuth (availability depends on plan, region and workspace settings; the connector must be enabled for the conversation).
- Keep the local stdio entry for desktop clients: both serve the same memory.

### Security checklist before exposing Lifemem publicly

- [ ] Auth enabled; long random token or OAuth; stored in a password manager
- [ ] HTTPS only, certificate auto-renewed
- [ ] `health` / `private` records excluded remotely
- [ ] Disk encryption on, encrypted backups tested (restore once)
- [ ] No real personal data in logs or repo
- [ ] Rate limiting on; server kept up to date

## Today's alternative

Until v0.4 ships, use Lifemem from desktop clients on the machine where it runs. If you want running questions answered from your phone today, a hosted Garmin/Strava MCP connector is the practical option for that specific job; Lifemem can later sit next to it as the memory layer.
