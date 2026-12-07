# Gemini Filesystem Remote MCP Server

A production-grade, security-hardened local filesystem **Remote MCP Server** using Node.js, TypeScript, Express, `@modelcontextprotocol/sdk` (Streamable HTTP transport), and a built-in **OAuth 2.1 + PKCE (`S256`)** authorization server tailored for **Gemini Web App Custom Connected Apps** (`gemini.google.com` and `gemini.google.com/devmode`).

---

## Features & Security Controls

- **Streamable HTTP MCP Transport (`/mcp`)**: Full `POST`, `GET`, and `DELETE` support per the MCP specification, protected by Bearer JWT authentication (`401` + `WWW-Authenticate: Bearer resource_metadata=...`).
- **OAuth 2.1 + PKCE (`S256`) Authorization Server**:
  - Discovery metadata at `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server`.
  - RFC 7591 Dynamic Client Registration (`POST /oauth/register`) persisted to `./data/oauth-clients.json`, plus static `.env` fallback (`STATIC_CLIENT_ID` / `STATIC_CLIENT_SECRET`).
  - Strict Redirect URI allowlist (`https://oauth-redirect.googleusercontent.com/r/*`, `https://oauth-redirect-sandbox.googleusercontent.com/r/*`, `https://oauth-redirect-test.googleusercontent.com/r/*`, `http://localhost:*`, `http://127.0.0.1:*`).
  - Timing-safe, rate-limited, CSRF-protected consent page at `/oauth/authorize` gated by `ADMIN_PASSPHRASE`.
  - Short-lived single-use authorization codes (60s), signed HS256 JWT access tokens (1h), rotating refresh tokens (30d), and RFC 7009 token revocation (`POST /oauth/revoke`).
- **Strictly Sandboxed Filesystem Tools** (all paths constrained inside `SANDBOX_DIR`, default `./gemini-workspace`):
  - `list_directory` (read-only)
  - `read_file` with `startLine` / `endLine` pagination (read-only)
  - `search_files` with filename/content & glob matching (read-only)
  - `write_file` (create/overwrite UTF-8 files)
  - `append_file` (append UTF-8 text)
  - `delete_file` is **disabled by default** (`ALLOW_DELETE=false`)
  - Every tool invocation is logged to `./audit.log` outside the sandbox.

---

## Setup & Verification

```bash
# 1. Install dependencies
npm install

# 2. Generate .env secrets and create ./gemini-workspace
npm run setup

# 3. Build TypeScript
npm run build

# 4. Run automated security & protocol verification suite
npm test

# 5. Start the server (listens on http://127.0.0.1:3333)
npm start
```

---

## 1. Testing Locally with MCP Inspector

Make sure `.env` has `PUBLIC_BASE_URL=http://localhost:3333` and start the server in Terminal 1:

```bash
npm start
```

In Terminal 2, launch the official MCP Inspector:

```bash
npx @modelcontextprotocol/inspector
```

In the Inspector UI:
1. Set **Transport Type** to `Streamable HTTP`.
2. Set **URL** to `http://localhost:3333/mcp`.
3. Click **Connect** (or open **Authentication / OAuth** settings in Inspector to run the OAuth 2.1 PKCE flow against `http://localhost:3333`).
4. When prompted by the consent page, enter your `ADMIN_PASSPHRASE` from `.env` and approve access.
5. Test `list_directory`, `write_file`, `read_file`, `search_files`, and `append_file` inside `./gemini-workspace`.

---

## 2. Exposing Over HTTPS with Cloudflare Tunnel

Gemini Web App requires an **HTTPS** endpoint for Custom Connected Apps.

### Option A: Quick Ephemeral Tunnel (Fastest for Testing)

1. Start a quick Cloudflare Tunnel pointing at your local server port (`3333`):
   ```bash
   cloudflared tunnel --protocol http2 --edge-ip-version 4 --url http://localhost:3333
   ```
2. Copy the HTTPS URL printed by `cloudflared` (e.g., `https://random-words-here.trycloudflare.com`).
3. Update `PUBLIC_BASE_URL` in `.env` (no trailing slash):
   ```dotenv
   PUBLIC_BASE_URL=https://random-words-here.trycloudflare.com
   ```
4. Start (or restart) the MCP server so its OAuth discovery metadata and JWT `issuer` match the HTTPS tunnel URL:
   ```bash
   npm start
   ```

### Option B: Permanent Named Cloudflare Tunnel (Recommended for Daily Use)

Quick `.trycloudflare.com` URLs change every time you restart `cloudflared`, which forces you to re-register the URL in Gemini. For a stable HTTPS domain:

1. Authenticate `cloudflared` with your Cloudflare account:
   ```bash
   cloudflared tunnel login
   ```
2. Create a named tunnel:
   ```bash
   cloudflared tunnel create gemini-mcp
   ```
3. Route a subdomain you own on Cloudflare to the tunnel (replace `mcp.yourdomain.com`):
   ```bash
   cloudflared tunnel route dns gemini-mcp mcp.yourdomain.com
   ```
4. Create `~/.cloudflared/config.yml` (replace `<TUNNEL_UUID>` and username):
   ```yaml
   tunnel: <TUNNEL_UUID>
   credentials-file: /home/<USER>/.cloudflared/<TUNNEL_UUID>.json

   ingress:
     - hostname: mcp.yourdomain.com
       service: http://localhost:3333
     - service: http_status:404
   ```
5. Update `.env`:
   ```dotenv
   PUBLIC_BASE_URL=https://mcp.yourdomain.com
   ```
6. Run the permanent tunnel and the MCP server:
   ```bash
   cloudflared tunnel run gemini-mcp
   npm start
   ```

---

## 3. Connecting to Gemini Web App (`gemini.google.com`)

1. Ensure both `npm start` and your `cloudflared` HTTPS tunnel are running, and `PUBLIC_BASE_URL` in `.env` matches the exact `https://...` tunnel origin.
2. Open **[gemini.google.com](https://gemini.google.com)** (or **[gemini.google.com/devmode](https://gemini.google.com/devmode)**).
3. Go to **Settings -> Connected Apps -> Add a custom app** (or **Custom MCP Server** in Dev Mode).
4. Enter your MCP endpoint URL:
   ```text
   https://<your-tunnel-domain>/mcp
   ```
5. Authentication mode:
   - **Automatic (OAuth 2.1 Dynamic Client Registration)**: Leave client credentials blank if supported—Gemini will discover `/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server`, and register automatically at `/oauth/register`.
   - **Manual Client Credentials Fallback**: If prompted for Client ID / Client Secret, copy `STATIC_CLIENT_ID` and `STATIC_CLIENT_SECRET` from your `.env` file.
6. When Gemini opens the OAuth consent popup, verify the requested scopes (`files:read`, `files:write`) and sandbox folder path, enter your `ADMIN_PASSPHRASE` from `.env`, and click **Approve Access**.

