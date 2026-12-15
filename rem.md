# 🐳 Docker VPS Deploy Discord Bot

> **⚠️ PROPRIETARY — ALL RIGHTS RESERVED**
> This project is NOT open source. Unauthorized copying, modification,
> or distribution is strictly prohibited.

---

## 📜 Copyright Notice

**Copyright © 2026 [YOUR NAME]. All Rights Reserved.**

This software and its source code are the exclusive property of
[YOUR NAME]. No part of this project may be copied, reproduced,
modified, distributed, or used in any form without prior written
permission from the owner.

See the [LICENSE](LICENSE) file for full terms.

---

## 🚫 Do NOT

- ❌ Copy this code into your own bot
- ❌ Fork this repo and re-publish it
- ❌ Re-distribute the code in any form
- ❌ Remove this copyright notice
- ❌ Use for commercial purposes without permission

## ✅ Allowed

- ✅ View the code
- ✅ Contact the owner for licensing
- ✅ Report bugs or issues (if you have permission)

---

## 🐳 About

A Discord bot that deploys **Docker containers as VPS instances** with:

- 🔑 SSH access (root password + port)
- 🌐 **sshx** web SSH (browser terminal)
- 🌩️ **Cloudflare Tunnel** for public exposure
- 🔌 Port forwarding via socat
- 📊 VPS management (start/stop/restart/delete/reinstall)
- 🛡️ Admin controls (prefix, limits, free deploy toggle)

---

## 📦 Commands

| Command | Description |
|---|---|
| `!deploy <os> <ram_mb> <cpu> <disk_gb>` | Create a VPS |
| `!vps` | List your VPS |
| `!info <id>` | Show VPS details |
| `!ssh <id>` | SSH credentials |
| `!sshx <id>` | Web SSH link |
| `!tunnel <id>` | Start Cloudflare Tunnel |
| `!exec <id> <cmd>` | Run command in VPS |
| `!start/stop/restart/delete <id>` | Power control |
| `!reinstall <id> [os]` | Reinstall OS |
| `!addport <id> <cport> [hport]` | Add port forward |
| `!ports <id>` | List port forwards |
| `!delport <port_id>` | Remove port forward |
| `!os` | List available OS images |
| `!stats` | Bot statistics |
| `!help` | Command list |

**Admin commands:**
`!addadmin`, `!removeadmin`, `!listadmins`, `!setprefix`,
`!free_deploy on|off`, `!setlimit`, `!allvps`, `!cleanup`

---

## 🚀 Setup (For Licensed Users Only)

> ⚠️ **Only proceed if you have written permission from [YOUR NAME].**

1. Clone the repo (if you have access)
2. Create `.env` from `.env.example`
3. Fill in `DISCORD_TOKEN`, `MAIN_ADMIN_ID`, optional `CLOUDFLARE_TUNNEL_TOKEN`
4. Run:
   ```bash
   docker compose up -d --build
