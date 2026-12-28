# Crossby Usage Relay & Mobile PWA

Self-hosted, outbound-only Cloudflare Worker + D1 relay that mirrors the
read-only quota snapshot from **Crossby Usage** on your Mac to an installable
iOS / Android Progressive Web App (PWA) with one-time QR pairing and revocable
per-device tokens.

## Security model
- **No inbound ports on your Mac:** the Mac app pushes snapshots outward over HTTPS.
- **Separated credentials:**
  - `ADMIN_TOKEN` (Worker secret, stored in macOS Keychain by `Crossby Usage.app`) can push snapshots (`PUT /v1/usage`), mint pairing codes (`POST /v1/pair`), and list/revoke devices (`GET /v1/devices`, `DELETE /v1/devices/:id`).
  - **Device tokens** (`dvc_...`, stored SHA-256 hashed in D1) are strictly read-only (`GET /v1/usage`) plus self-disconnect (`POST /v1/unpair`).
- **One-time QR pairing:** codes carry 192 bits of entropy, expire in 5 minutes, are delivered in the URL **fragment** (`/#pair=...`) so they stay out of request paths/logs/`Referer`, and are atomically marked used in D1.
- **Data minimization:** `PUT /v1/usage` allowlists display fields (plus optional `tool_order`) and strips `account_key` and unknown keys.
- **No caching of API data:** `/v1/*` responses send `Cache-Control: no-store`. The Service Worker uses network-first caching for the static app shell only (falling back to cache when offline) and never caches `/v1/*`.

## Deploy to Cloudflare (free tier)

```bash
cd relay

# 1. Authenticate Wrangler (once)
npx wrangler login

# 2. Create your local Wrangler config and D1 database
cp wrangler.example.toml wrangler.toml
npx wrangler d1 create crossby-usage-relay
# Paste the printed database_id into wrangler.toml (gitignored)

# 3. Apply the schema
npx wrangler d1 execute crossby-usage-relay --remote --file=./schema.sql

# 4. Generate and upload a strong ADMIN_TOKEN (save it — you'll paste it in Crossby Usage.app)
openssl rand -base64 32 | tr '+/' '-_' | tr -d '='
npx wrangler secret put ADMIN_TOKEN

# 5. Deploy the Worker + PWA assets
npx wrangler deploy
```

Then open **Crossby Usage** in your Mac menu bar → click the **phone icon** →
paste your Worker URL (`https://crossby-usage-relay.<subdomain>.workers.dev`) and
`ADMIN_TOKEN` → click **Save & Sync** → press **Pair Phone or Tablet** and scan
the QR code on iOS or Android. Add it to your Home Screen from Safari / Chrome.

The PWA mirrors the Mac popover: inline `session/overall%` summary pills,
reset-horizon colors, external links to each provider's web usage dashboard,
stale detection (`Mac may be asleep`), and Mac-synced tool ordering (with local
reordering and **Use Mac order** reset inside the **This device** drawer).

## API (for Scriptable, Shortcuts, KWGT, or custom clients)

| Method & Path | Auth | Purpose |
| --- | --- | --- |
| `GET /health` | None | Liveness probe |
| `PUT /v1/usage` | `ADMIN_TOKEN` | Upload sanitized usage snapshot (and optional `tool_order`) |
| `GET /v1/usage` | Device or admin token | Read latest snapshot and optional `tool_order` |
| `POST /v1/pair` | `ADMIN_TOKEN` | Mint a 5-minute one-time pairing code |
| `POST /v1/pair/claim` | Valid pairing code | Exchange code for a read-only device token |
| `POST /v1/unpair` | Device token | Revoke the calling device |
| `GET /v1/devices` | `ADMIN_TOKEN` | List connected devices |
| `DELETE /v1/devices/:id` | `ADMIN_TOKEN` | Revoke a device immediately |

## Run tests locally

Requires Node.js 22.5+ (uses built-in `node:test` and `node:sqlite`, zero npm dependencies):

```bash
node --test relay/test/relay.test.mjs
```
