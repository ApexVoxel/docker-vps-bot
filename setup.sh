#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════
#  Docker VPS Bot — Full Auto Setup Script
#  Upload this + bot.py to GitHub, then run on VPS
#  Usage: curl -fsSL <raw-url>/setup.sh | bash
# ═══════════════════════════════════════════════════════════════

set -euo pipefail

# ─── EDIT THIS BEFORE UPLOADING TO GITHUB ─────────────────────
GITHUB_USER="YOUR_GITHUB_USERNAME"
GITHUB_REPO="docker-vps-bot"
GITHUB_BRANCH="main"
# ──────────────────────────────────────────────────────────────

RAW_BASE="https://raw.githubusercontent.com/${GITHUB_USER}/${GITHUB_REPO}/${GITHUB_BRANCH}"
INSTALL_DIR="/opt/docker-vps-bot"

# ─── Colors ───────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

log()  { echo -e "${CYAN}[*]${NC} $*"; }
ok()   { echo -e "${GREEN}[✓]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }
err()  { echo -e "${RED}[✗]${NC} $*" >&2; }
die()  { err "$*"; exit 1; }

# ─── Root check ───────────────────────────────────────────────
if [ "${EUID:-0}" -ne 0 ]; then
    die "Please run as root (sudo bash setup.sh)"
fi

# ─── TTY check for prompts ────────────────────────────────────
if [ -r /dev/tty ]; then
    TTY_DEV=/dev/tty
else
    TTY_DEV=/dev/stdin
fi

# ─── Banner ───────────────────────────────────────────────────
cat <<'BANNER'

╔══════════════════════════════════════════════════════════╗
║                                                          ║
║        🐳  Docker VPS Bot — Full Auto Setup              ║
║                                                          ║
╚══════════════════════════════════════════════════════════╝

BANNER

# ═══════════════════════════════════════════════════════════════
#  1. SYSTEM UPDATE
# ═══════════════════════════════════════════════════════════════
log "Running apt update & upgrade (2-3 minutes)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get upgrade -y \
    -o Dpkg::Options::="--force-confdef" \
    -o Dpkg::Options::="--force-confold"
ok "System updated"

# ═══════════════════════════════════════════════════════════════
#  2. PREREQUISITES
# ═══════════════════════════════════════════════════════════════
log "Installing prerequisites..."
apt-get install -y curl ca-certificates gnupg git jq
ok "Prerequisites installed"

# ═══════════════════════════════════════════════════════════════
#  3. DOCKER INSTALL
# ═══════════════════════════════════════════════════════════════
if command -v docker >/dev/null 2>&1 && docker --version >/dev/null 2>&1; then
    ok "Docker already installed: $(docker --version)"
else
    log "Installing Docker..."
    curl -fsSL https://get.docker.com | sh
    ok "Docker installed"
fi

if docker compose version >/dev/null 2>&1; then
    ok "Docker Compose plugin available"
else
    log "Installing Docker Compose plugin..."
    apt-get install -y docker-compose-plugin
    ok "Docker Compose plugin installed"
fi

systemctl enable docker >/dev/null 2>&1 || true
systemctl start docker  >/dev/null 2>&1 || true

# ═══════════════════════════════════════════════════════════════
#  4. INTERACTIVE PROMPTS
# ═══════════════════════════════════════════════════════════════
echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  🔑  Discord Bot Credentials"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

read -rsp "Discord Bot Token: " DISCORD_TOKEN < "$TTY_DEV"
echo ""
[ -z "$DISCORD_TOKEN" ] && die "Discord token is required"

read -rp "Your Discord User ID (Main Admin): " MAIN_ADMIN_ID < "$TTY_DEV"
[ -z "$MAIN_ADMIN_ID" ] && die "Main Admin ID is required"

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  🌩️  Cloudflare Tunnel (Optional)"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Leave empty and press Enter to skip."
echo ""

read -rsp "Cloudflare Tunnel Token: " CLOUDFLARE_TOKEN < "$TTY_DEV"
echo ""
if [ -z "$CLOUDFLARE_TOKEN" ]; then
    warn "Cloudflare Tunnel disabled (no token provided)"
fi

# ═══════════════════════════════════════════════════════════════
#  5. HOST IP DETECTION
# ═══════════════════════════════════════════════════════════════
log "Detecting host public IP..."
HOST_IP=$(curl -fsS --max-time 8 https://api.ipify.org 2>/dev/null || echo "")
if [ -z "$HOST_IP" ]; then
    HOST_IP="auto"
    warn "Could not detect public IP — will auto-detect at runtime"
else
    ok "Host IP: $HOST_IP"
fi

# ═══════════════════════════════════════════════════════════════
#  6. INSTALL DIRECTORY
# ═══════════════════════════════════════════════════════════════
mkdir -p "$INSTALL_DIR/data"
cd "$INSTALL_DIR"
log "Install directory: $INSTALL_DIR"

# ═══════════════════════════════════════════════════════════════
#  7. DOWNLOAD bot.py FROM GITHUB
# ═══════════════════════════════════════════════════════════════
log "Downloading bot.py from GitHub..."
if ! curl -fsSL --max-time 30 "$RAW_BASE/bot.py" -o bot.py; then
    die "Failed to download bot.py from $RAW_BASE/bot.py — check GITHUB_USER/GITHUB_REPO"
fi
[ -s bot.py ] || die "Downloaded bot.py is empty"

# Sanity check
if ! grep -q "commands.Bot" bot.py; then
    die "Downloaded bot.py doesn't look valid (missing 'commands.Bot')"
fi
ok "bot.py downloaded ($(wc -c < bot.py) bytes)"

# ═══════════════════════════════════════════════════════════════
#  8. WRITE requirements.txt
# ═══════════════════════════════════════════════════════════════
cat > requirements.txt <<'REQEOF'
discord.py>=2.3.0
docker>=6.1.0
requests>=2.31.0
python-dotenv>=1.0.0
REQEOF
ok "requirements.txt created"

# ═══════════════════════════════════════════════════════════════
#  9. WRITE Dockerfile
# ═══════════════════════════════════════════════════════════════
cat > Dockerfile <<'DOCKEREOF'
FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py .

RUN mkdir -p /app/data

ENV VPS_DB_PATH=/app/data/docker_vps.db \
    PYTHONUNBUFFERED=1

CMD ["python", "bot.py"]
DOCKEREOF
ok "Dockerfile created"

# ═══════════════════════════════════════════════════════════════
# 10. WRITE docker-compose.yml
# ═══════════════════════════════════════════════════════════════
cat > docker-compose.yml <<'COMPOSEEOF'
services:
  docker-vps-bot:
    build: .
    container_name: docker-vps-bot
    restart: unless-stopped
    env_file: .env
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - ./data:/app/data
    network_mode: host
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
COMPOSEEOF
ok "docker-compose.yml created"

# ═══════════════════════════════════════════════════════════════
# 11. WRITE .env
# ═══════════════════════════════════════════════════════════════
cat > .env <<ENVEOF
# ─── Discord ────────────────────────────────────────────
DISCORD_TOKEN=${DISCORD_TOKEN}
BOT_PREFIX=!
MAIN_ADMIN_ID=${MAIN_ADMIN_ID}

# ─── Host ───────────────────────────────────────────────
HOST_IP=${HOST_IP}

# ─── Database ───────────────────────────────────────────
VPS_DB_PATH=/app/data/docker_vps.db

# ─── Limits ─────────────────────────────────────────────
MAX_VPS_PER_USER=2
DEFAULT_RAM_MB=1024
DEFAULT_CPU=1.0
DEFAULT_DISK_GB=10
DEFAULT_EXPIRY_DAYS=30

# ─── Port Range ─────────────────────────────────────────
PORT_RANGE_START=20000
PORT_RANGE_END=50000

# ─── Cloudflare Tunnel ──────────────────────────────────
CLOUDFLARE_TUNNEL_TOKEN=${CLOUDFLARE_TOKEN}

# ─── sshx ───────────────────────────────────────────────
SSHX_ENABLED=true
ENVEOF
chmod 600 .env
ok ".env created (permissions: 600)"

# ═══════════════════════════════════════════════════════════════
# 12. BUILD & START
# ═══════════════════════════════════════════════════════════════
log "Building Docker image (2-3 minutes)..."
docker compose build
ok "Image built"

log "Starting bot..."
docker compose up -d
ok "Bot started"

# ═══════════════════════════════════════════════════════════════
# 13. STATUS
# ═══════════════════════════════════════════════════════════════
sleep 5
echo ""
log "Container status:"
docker compose ps
echo ""
log "Recent logs:"
echo "─────────────────────────────────────────────"
docker compose logs --tail=30
echo "─────────────────────────────────────────────"

echo ""
ok "═══════════════════════════════════════════════════════"
ok "  🎉  Setup Complete!"
ok "═══════════════════════════════════════════════════════"
echo ""
echo "  📋 NEXT STEPS"
echo ""
echo "  1. Go to your Discord server"
echo "  2. Run:  !active ᴍʀ.ʙᴏᴏᴍʙᴀꜱᴋɪᴛ-licence-28372719282828"
echo "  3. Then:  !help"
echo ""
echo "  📁 Install dir : $INSTALL_DIR"
echo "  📄 View logs   : cd $INSTALL_DIR && docker compose logs -f"
echo "  🔄 Restart     : cd $INSTALL_DIR
