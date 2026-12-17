# GPT Workbench

<p align="center">
  <b>All-in-One ChatGPT / Codex Account Registration, Credential Ops, Team Workspace & External Push Workbench</b>
</p>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <a href="README_en.md">English</a>
</p>

> Disclaimer: This project is intended for automation engineering research and personal account operations. Please comply with applicable laws and target service terms.

---

## Key Features

- **Protocol Registration & Task Orchestration**: Headless protocol registration engine with concurrent batch tasks, live SSE log streaming, per-account proxy pool assignment, multi-source mailbox pools (private domain mailbox, iCloud Hide My Email, Outlook/Hotmail OAuth, custom mail URL), and optional SMS verification.
- **Credential Lifecycle Operations**:
  - Bulk import (`email----password----2fa_secret`), single/batch automated login, and Refresh Token (RT) backfill.
  - **Automated 2FA Binding & Rotation**: Reuses existing credentials when accepted, falls back to login if re-auth is required, persists the verified new secret before removing the old authenticator.
  - **Local 2FA Generator**: Browser-only batch TOTP code generator that keeps secrets strictly in client memory.
  - **Health Probing & Scheduled Auto-Refresh**: Separates access-token expiry, upstream revocation (`token_revoked`), and Codex-only 401s; rotates expiring OAuth tokens in the background while preserving existing RTs.
- **Team Workspace & Subscription Workflows**:
  - Auto-join ChatGPT Team workspaces via invite links (`https://chatgpt.com/invite#...`) during registration or in single/batch mode (including `request-seat`).
  - Plus/Team trial probing, protocol payment link extraction with separate Checkout/Approve proxy pools, and durable UPI status monitoring.
- **External Push Integrations**:
  - **Cockpit Tools Desktop Push**: Single or batch push to local Cockpit Tools via `cockpit-tools://import?provider=codex&import_url=...&auto_import=1` backed by 256-bit short-lived in-memory signed tickets (5-min TTL, limited downloads, live fetch status feedback, JSON copy fallback).
  - Supports **Sub2API**, **CLIProxyAPI (CPA)**, **Team Manager**, and **CodexProxy**.

---

## Quick Start (Docker Compose)

```bash
git clone https://github.com/hquip/gpt-workbench.git
cd gpt-workbench
docker compose -f docker-compose.server.yml up -d --build
```

Open the web UI to set the administrator password on first launch, then configure mailboxes, proxies, and push targets under **Settings**.

---

## Local Development

```bash
# Backend
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scriptsctivate
pip install -r requirements.txt
python main.py

# Frontend
cd frontend
npm ci
npm run dev
```

---

## Credits

- Built and extended on top of the open-source foundation of [zc-zhangchen/any-auto-register](https://github.com/zc-zhangchen/any-auto-register).
