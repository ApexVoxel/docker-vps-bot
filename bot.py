"""
Docker VPS Deploy Discord Bot
Copyright (c) 2026 [YOUR NAME]. All Rights Reserved.

This file is proprietary and confidential. Unauthorized copying,
modification, or distribution of this file, via any medium, is
strictly prohibited without written permission from the owner.
"""

import discord
from discord.ext import commands, tasks
import docker
import docker.errors
import asyncio
import sqlite3
import secrets
import string
import os
import json
import logging
import re
import base64
import requests
import time
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from dotenv import load_dotenv

load_dotenv()

# ═══════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ═══════════════════════════════════════════════════════════════════════════

DISCORD_TOKEN = os.getenv('DISCORD_TOKEN')
BOT_NAME = os.getenv('BOT_NAME', 'Docker-VPS')
BOT_VERSION = os.getenv('BOT_VERSION', '1.0')
PREFIX = os.getenv('BOT_PREFIX', os.getenv('PREFIX', '!')).strip() or '!'
MAIN_ADMIN_ID = int(os.getenv('MAIN_ADMIN_ID', '0'))
HOST_IP = os.getenv('HOST_IP', '').strip()

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
VPS_DB_PATH = os.path.abspath(os.getenv('VPS_DB_PATH', os.path.join(BOT_DIR, 'docker_vps.db')))

# Activation
LICENSE_CODE = os.getenv('BOT_LICENSE_CODE', 'ᴍʀ.ʙᴏᴏᴍʙᴀꜱᴋɪᴛ-licence-28372719282828')
BOT_THUMBNAIL_URL = os.getenv('BOT_THUMBNAIL_URL', 'https://horizontal-emerald-p9kybv8t.edgeone.dev/')

# Limits
MAX_VPS_PER_USER = int(os.getenv('MAX_VPS_PER_USER', '2'))
DEFAULT_RAM_MB = int(os.getenv('DEFAULT_RAM_MB', '1024'))
DEFAULT_CPU = float(os.getenv('DEFAULT_CPU', '1.0'))
DEFAULT_DISK_GB = int(os.getenv('DEFAULT_DISK_GB', '10'))
PORT_RANGE_START = int(os.getenv('PORT_RANGE_START', '20000'))
PORT_RANGE_END = int(os.getenv('PORT_RANGE_END', '50000'))
DEFAULT_EXPIRY_DAYS = int(os.getenv('DEFAULT_EXPIRY_DAYS', '30'))

# Cloudflare
CLOUDFLARE_TUNNEL_TOKEN = os.getenv('CLOUDFLARE_TUNNEL_TOKEN', '').strip()

# SSHX
SSHX_ENABLED = os.getenv('SSHX_ENABLED', 'true').strip().lower() in ('1', 'true', 'yes', 'on')

OS_IMAGES = {
    'ubuntu:22.04': {'image': 'ubuntu:22.04', 'label': 'Ubuntu 22.04 LTS'},
    'ubuntu:24.04': {'image': 'ubuntu:24.04', 'label': 'Ubuntu 24.04 LTS'},
    'debian:11': {'image': 'debian:11', 'label': 'Debian 11 (Bullseye)'},
    'debian:12': {'image': 'debian:12', 'label': 'Debian 12 (Bookworm)'},
    'alpine:3.19': {'image': 'alpine:3.19', 'label': 'Alpine 3.19'},
    'alpine:3.20': {'image': 'alpine:3.20', 'label': 'Alpine 3.20'},
    'rockylinux:9': {'image': 'rockylinux:9', 'label': 'Rocky Linux 9'},
    'almalinux:9': {'image': 'almalinux:9', 'label': 'AlmaLinux 9'},
    'centos:stream9': {'image': 'quay.io/centos/centos:stream9', 'label': 'CentOS Stream 9'},
}

# ═══════════════════════════════════════════════════════════════════════════
# LOGGING
# ═══════════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler('bot.log'), logging.StreamHandler()]
)
logger = logging.getLogger('docker_vps_bot')

# ═══════════════════════════════════════════════════════════════════════════
# DOCKER CLIENT
# ═══════════════════════════════════════════════════════════════════════════

docker_client = None
try:
    docker_client = docker.from_env()
    docker_client.ping()
    logger.info("✅ Docker daemon connected")
except Exception as e:
    logger.error(f"❌ Docker daemon connection failed: {e}")

def require_docker():
    if not docker_client:
        raise RuntimeError("Docker daemon is not available. Make sure /var/run/docker.sock is mounted.")

# ═══════════════════════════════════════════════════════════════════════════
# UTILITIES
# ═══════════════════════════════════════════════════════════════════════════

def generate_password(length: int = 16) -> str:
    charset = string.ascii_letters + string.digits + "!@#$%^&*"
    return ''.join(secrets.choice(charset) for _ in range(length))

def sanitize_name(name: str) -> str:
    name = re.sub(r'[^a-zA-Z0-9-]', '-', name.lower())
    name = name.strip('-')[:40]
    return name or 'vps'

_cached_host_ip: Optional[str] = None

def get_host_ip() -> str:
    global _cached_host_ip
    if HOST_IP and HOST_IP != 'auto':
        return HOST_IP
    if _cached_host_ip:
        return _cached_host_ip
    try:
        r = requests.get('https://api.ipify.org', timeout=5)
        if r.status_code == 200:
            _cached_host_ip = r.text.strip()
            return _cached_host_ip
    except Exception:
        pass
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        _cached_host_ip = s.getsockname()[0]
        s.close()
    except Exception:
        _cached_host_ip = '127.0.0.1'
    return _cached_host_ip

def is_admin_user(user_id) -> bool:
    uid = str(user_id)
    if uid == str(MAIN_ADMIN_ID):
        return True
    conn = get_db()
    row = conn.execute('SELECT 1 FROM admins WHERE user_id = ?', (uid,)).fetchone()
    conn.close()
    return bool(row)

# ═══════════════════════════════════════════════════════════════════════════
# DATABASE
# ═══════════════════════════════════════════════════════════════════════════

def get_db():
    conn = sqlite3.connect(VPS_DB_PATH, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('''CREATE TABLE IF NOT EXISTS admins (user_id TEXT PRIMARY KEY)''')
    cur.execute('''CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)''')
    cur.execute('''CREATE TABLE IF NOT EXISTS vps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        container_id TEXT,
        container_name TEXT UNIQUE NOT NULL,
        ram_mb INTEGER NOT NULL,
        cpu REAL NOT NULL,
        disk_gb INTEGER NOT NULL,
        os_image TEXT NOT NULL,
        ssh_port INTEGER,
        root_password TEXT,
        status TEXT DEFAULT 'stopped',
        created_at TEXT NOT NULL,
        expires_at TEXT,
        sshx_url TEXT,
        suspended INTEGER DEFAULT 0
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS port_forwards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        vps_id INTEGER NOT NULL,
        container_port INTEGER NOT NULL,
        host_port INTEGER NOT NULL,
        protocol TEXT DEFAULT 'tcp',
        socat_container TEXT,
        created_at TEXT NOT NULL
    )''')
    for k, v in {
        'free_deploy_enabled': '0',
        'max_vps_per_user': str(MAX_VPS_PER_USER),
        'bot_prefix': PREFIX,
        'activated': '0',
    }.items():
        cur.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (k, v))
    if MAIN_ADMIN_ID:
        cur.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (str(MAIN_ADMIN_ID),))
    conn.commit()
    conn.close()

init_db()

def get_setting(key: str, default=None) -> Optional[str]:
    conn = get_db()
    row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    conn.close()
    return row[0] if row else default

def set_setting(key: str, value):
    conn = get_db()
    conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (key, str(value)))
    conn.commit()
    conn.close()

# ═══════════════════════════════════════════════════════════════════════════
# ACTIVATION SYSTEM
# ═══════════════════════════════════════════════════════════════════════════

class NotActivated(commands.CheckFailure):
    """Raised when the bot has not been activated yet."""
    pass

def is_activated() -> bool:
    return get_setting('activated', '0') == '1'

def activate_bot():
    set_setting('activated', '1')
    logger.info("🔓 Bot activated successfully")

def deactivate_bot():
    set_setting('activated', '0')
    logger.info("🔒 Bot deactivated")

# ═══════════════════════════════════════════════════════════════════════════
# VPS SETUP SCRIPT
# ═══════════════════════════════════════════════════════════════════════════

VPS_SETUP_SCRIPT = r'''#!/bin/sh
set -e

echo "[vps-setup] Starting setup..."

if command -v apt-get >/dev/null 2>&1; then
    echo "[vps-setup] apt-get detected"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || true
    apt-get install -y -qq openssh-server curl ca-certificates procps iproute2 iputils-ping dnsutils net-tools nano vim sudo bash 2>/dev/null || true
elif command -v apk >/dev/null 2>&1; then
    echo "[vps-setup] apk detected"
    apk add --no-cache openssh shadow curl ca-certificates procps iproute2 iputils bind-tools net-tools nano vim sudo bash 2>/dev/null || true
elif command -v dnf >/dev/null 2>&1; then
    echo "[vps-setup] dnf detected"
    dnf install -y -q openssh-server curl ca-certificates procps iproute iputils bind-utils net-tools nano vim sudo 2>/dev/null || true
elif command -v yum >/dev/null 2>&1; then
    echo "[vps-setup] yum detected"
    yum install -y -q openssh-server curl ca-certificates procps iproute iputils bind-utils net-tools nano vim sudo 2>/dev/null || true
fi

echo "[vps-setup] Configuring SSH..."
mkdir -p /var/run/sshd /run/sshd /etc/ssh/sshd_config.d

if [ -n "$ROOT_PASSWORD" ]; then
    echo "root:${ROOT_PASSWORD}" | chpasswd || true
    echo "[vps-setup] Root password set"
fi

if [ ! -f /etc/ssh/ssh_host_rsa_key ]; then
    ssh-keygen -A || true
fi

if [ -f /etc/ssh/sshd_config ]; then
    sed -i 's/^#*PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config || true
    sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config || true
    sed -i 's/^#*PubkeyAuthentication.*/PubkeyAuthentication yes/' /etc/ssh/sshd_config || true
    sed -i 's/^#*UsePAM.*/UsePAM yes/' /etc/ssh/sshd_config || true
    sed -i 's/^#*KbdInteractiveAuthentication.*/KbdInteractiveAuthentication no/' /etc/ssh/sshd_config || true
fi

cat > /etc/ssh/sshd_config.d/00-vps.conf <<'SSHEOF'
Port 22
ListenAddress 0.0.0.0
PasswordAuthentication yes
PermitRootLogin yes
PubkeyAuthentication yes
UsePAM yes
MaxAuthTries 6
MaxSessions 10
PrintMotd no
TCPKeepAlive yes
SSHEOF

if ! grep -q "^Include /etc/ssh/sshd_config.d" /etc/ssh/sshd_config 2>/dev/null; then
    echo "Include /etc/ssh/sshd_config.d/*.conf" >> /etc/ssh/sshd_config
fi

mkdir -p /etc/profile.d
cat > /etc/profile.d/vps-env.sh <<'ENVEOF'
export HOME="${HOME:-/root}"
export USER="${USER:-root}"
export LOGNAME="${LOGNAME:-root}"
export SHELL="${SHELL:-/bin/bash}"
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:${PATH:-}"
ENVEOF
chmod 0644 /etc/profile.d/vps-env.sh

if [ "$INSTALL_SSHX" = "true" ]; then
    echo "[vps-setup] Installing sshx..."
    ARCH=$(uname -m)
    case "$ARCH" in
        x86_64) SSHX_ARCH="x86_64" ;;
        aarch64|arm64) SSHX_ARCH="aarch64" ;;
        armv7l) SSHX_ARCH="armv7" ;;
        *) SSHX_ARCH="" ;;
    esac
    if [ -n "$SSHX_ARCH" ]; then
        curl -fsSL "https://s3.amazonaws.com/sshx/${SSHX_ARCH}/sshx" -o /usr/local/bin/sshx 2>/dev/null && chmod +x /usr/local/bin/sshx && echo "[vps-setup] sshx installed" || echo "[vps-setup] sshx download failed"
    fi
fi

if [ -n "$CF_TOKEN" ]; then
    echo "[vps-setup] Installing cloudflared..."
    ARCH=$(uname -m)
    case "$ARCH" in
        x86_64|amd64) CF_ARCH="amd64" ;;
        aarch64|arm64) CF_ARCH="arm64" ;;
        armv7l|armv6l) CF_ARCH="arm" ;;
        *) CF_ARCH="" ;;
    esac
    if [ -n "$CF_ARCH" ]; then
        curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${CF_ARCH}" -o /usr/local/bin/cloudflared 2>/dev/null && chmod +x /usr/local/bin/cloudflared && echo "[vps-setup] cloudflared installed" || echo "[vps-setup] cloudflared download failed"
    fi
    mkdir -p /etc/cloudflared
    echo "$CF_TOKEN" > /etc/cloudflared/tunnel-token
    chmod 0600 /etc/cloudflared/tunnel-token
fi

echo "[vps-setup] Setup complete. Starting sshd..."
exec /usr/sbin/sshd -D -e
'''

_VPS_SETUP_B64 = base64.b64encode(VPS_SETUP_SCRIPT.encode()).decode()

# ═══════════════════════════════════════════════════════════════════════════
# DOCKER VPS OPERATIONS
# ═══════════════════════════════════════════════════════════════════════════

async def allocate_host_port() -> int:
    conn = get_db()
    used = set()
    for row in conn.execute('SELECT host_port FROM port_forwards').fetchall():
        used.add(row[0])
    for row in conn.execute('SELECT ssh_port FROM vps WHERE ssh_port IS NOT NULL').fetchall():
        used.add(row[0])
    conn.close()
    for _ in range(500):
        port = secrets.randbelow(PORT_RANGE_END - PORT_RANGE_START) + PORT_RANGE_START
        if port not in used:
            return port
    raise RuntimeError("No free host ports available")

def _pull_image_if_needed(image: str):
    try:
        docker_client.images.get(image)
    except docker.errors.ImageNotFound:
        logger.info(f"Pulling image {image}...")
        docker_client.images.pull(image)

def create_vps_container(container_name: str, os_image: str, ram_mb: int, cpu: float,
                         ssh_port: int, root_password: str, install_sshx: bool = True,
                         cf_token: str = '') -> Dict[str, Any]:
    require_docker()
    cfg = OS_IMAGES.get(os_image)
    if not cfg:
        raise RuntimeError(f"Unsupported OS: {os_image}")

    _pull_image_if_needed(cfg['image'])

    env = {
        'ROOT_PASSWORD': root_password,
        'INSTALL_SSHX': 'true' if install_sshx else 'false',
        'CF_TOKEN': cf_token or '',
        'SETUP_SCRIPT_B64': _VPS_SETUP_B64,
    }

    command = ['/bin/sh', '-c', 'echo "$SETUP_SCRIPT_B64" | base64 -d > /tmp/setup.sh && /bin/sh /tmp/setup.sh']

    mem_bytes = int(ram_mb) * 1024 * 1024
    nano_cpus = int(float(cpu) * 1_000_000_000)

    container = docker_client.containers.run(
        image=cfg['image'],
        name=container_name,
        command=command,
        environment=env,
        ports={'22/tcp': ssh_port},
        mem_limit=mem_bytes,
        nano_cpus=nano_cpus,
        detach=True,
        restart_policy={'Name': 'unless-stopped'},
        hostname=container_name,
        init=True,
    )

    time.sleep(4)
    container.reload()
    if container.status != 'running':
        try:
            logs = container.logs(tail=40).decode('utf-8', errors='replace')
        except Exception:
            logs = '(no logs)'
        try:
            container.remove(force=True)
        except Exception:
            pass
        raise RuntimeError(f"Container exited immediately. Logs:\n{logs[-1500:]}")

    return {
        'container_id': container.id,
        'container_name': container_name,
        'ssh_port': ssh_port,
        'host_ip': get_host_ip(),
    }

def get_vps_container(container_id: str):
    if not docker_client:
        return None
    try:
        return docker_client.containers.get(container_id)
    except docker.errors.NotFound:
        return None
    except Exception as e:
        logger.error(f"Error getting container {container_id}: {e}")
        return None

def get_vps_container_status(container_id: str) -> str:
    container = get_vps_container(container_id) if container_id else None
    if not container:
        return 'deleted'
    try:
        container.reload()
        return container.status
    except Exception:
        return 'unknown'

def start_vps_container(container_id: str):
    c = get_vps_container(container_id)
    if not c:
        raise RuntimeError("Container not found")
    c.start()

def stop_vps_container(container_id: str):
    c = get_vps_container(container_id)
    if not c:
        raise RuntimeError("Container not found")
    c.stop(timeout=15)

def restart_vps_container(container_id: str):
    c = get_vps_container(container_id)
    if not c:
        raise RuntimeError("Container not found")
    c.restart(timeout=15)

def delete_vps_container(container_id: str):
    c = get_vps_container(container_id)
    if c:
        try:
            c.remove(force=True)
        except Exception as e:
            logger.warning(f"Error removing container: {e}")

def exec_in_container(container_id: str, command: str, timeout: int = 60) -> Tuple[int, str]:
    c = get_vps_container(container_id)
    if not c:
        raise RuntimeError("Container not found")
    c.reload()
    if c.status != 'running':
        raise RuntimeError("Container is not running")
    result = c.exec_run(['/bin/sh', '-c', command], demux=False)
    output = result.output.decode('utf-8', errors='replace') if result.output else ''
    return result.exit_code, output

def get_container_ip(container_id: str) -> Optional[str]:
    c = get_vps_container(container_id)
    if not c:
        return None
    c.reload()
    try:
        nets = c.attrs['NetworkSettings']['Networks']
        for net_name, info in nets.items():
            ip = info.get('IPAddress')
            if ip:
                return ip
    except Exception:
        pass
    return None

def create_socat_forward(vps_id: int, host_port: int, container_ip: str, container_port: int) -> str:
    require_docker()
    name = f'socat-{vps_id}-{host_port}'
    try:
        old = docker_client.containers.get(name)
        old.remove(force=True)
    except Exception:
        pass
    docker_client.containers.run(
        image='alpine:3.19',
        name=name,
        command=f'sh -c "apk add --no-cache socat >/dev/null 2>&1 && exec socat TCP-LISTEN:{host_port},fork,reuseaddr TCP:{container_ip}:{container_port}"',
        network_mode='host',
        detach=True,
        restart_policy={'Name': 'unless-stopped'},
    )
    return name

def remove_socat_forward(name: str):
    if not docker_client:
        return
    try:
        c = docker_client.containers.get(name)
        c.remove(force=True)
    except Exception:
        pass

# ═══════════════════════════════════════════════════════════════════════════
# BOT SETUP
# ═══════════════════════════════════════════════════════════════════════════

def _current_prefix():
    return get_setting('bot_prefix', PREFIX)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

def get_prefix(bot, message):
    return _current_prefix()

bot = commands.Bot(command_prefix=get_prefix, intents=intents, help_command=None)

COLOR_PRIMARY = 0x2c3e50
COLOR_SUCCESS = 0x27ae60
COLOR_ERROR = 0xe74c3c
COLOR_WARNING = 0xf39c12
COLOR_INFO = 0x3498db

# ═══════════════════════════════════════════════════════════════════════════
# EMBED HELPER (with bot logo)
# ═══════════════════════════════════════════════════════════════════════════

def make_embed(*, title=None, description=None, color=None, **kwargs):
    embed = discord.Embed(title=title, description=description, color=color, **kwargs)
    try:
        embed.set_thumbnail(url=BOT_THUMBNAIL_URL)
    except Exception:
        pass
    return embed

# ═══════════════════════════════════════════════════════════════════════════
# GLOBAL ACTIVATION CHECK
# ═══════════════════════════════════════════════════════════════════════════

ALLOWED_WHEN_LOCKED = {'active', 'help', 'ping', 'stats'}

@bot.check
async def globally_activated(ctx):
    if is_activated():
        return True
    cmd_name = ctx.command.name if ctx.command else None
    if cmd_name in ALLOWED_WHEN_LOCKED:
        return True
    raise NotActivated("Bot is not activated yet")

# ═══════════════════════════════════════════════════════════════════════════
# CHECK HELPERS
# ═══════════════════════════════════════════════════════════════════════════

def _check_admin(ctx):
    if is_admin_user(ctx.author.id):
        return True
    raise commands.CheckFailure("Admin permission required.")

def is_admin():
    return commands.check(_check_admin)

async def _get_vps_checked(ctx, vps_id, allow_admin=False):
    conn = get_db()
    row = conn.execute('SELECT * FROM vps WHERE id = ?', (vps_id,)).fetchone()
    conn.close()
    if not row:
        await ctx.send(f"❌ VPS #{vps_id} not found.")
        return None
    if str(row['user_id']) != str(ctx.author.id):
        if not (allow_admin and is_admin_user(ctx.author.id)):
            await ctx.send("❌ You don't own this VPS.")
            return None
    return row

# ═══════════════════════════════════════════════════════════════════════════
# COMMANDS
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name='active')
async def active_cmd(ctx, *, license_code: str = None):
    p = _current_prefix()
    if is_activated():
        await ctx.send(f"✅ Bot is already activated. Use `{p}help` to see commands.")
        return
    if not is_admin_user(ctx.author.id):
        await ctx.send("❌ Only admins can activate the bot.")
        return
    if not license_code:
        embed = make_embed(
            title="🔑 License Code Required",
            description=(
                f"**Usage:** `{p}active <license_code>`\n\n"
                f"Provide the license code you received.\n"
                f"Only admins can activate."
            ),
            color=COLOR_WARNING
        )
        await ctx.send(embed=embed)
        return
    if license_code.strip() != LICENSE_CODE:
        await ctx.send("❌ Invalid license code. Please check and try again.")
        logger.warning(f"Failed activation attempt by {ctx.author} ({ctx.author.id})")
        return
    activate_bot()
    embed = make_embed(
        title="🔓 Bot Activated Successfully",
        description=(
            f"**The bot has been unlocked.**\n\n"
            f"All commands are now available.\n"
            f"Use `{p}help` to see the full command list."
        ),
        color=COLOR_SUCCESS
    )
    await ctx.send(embed=embed)
    logger.info(f"✅ Bot activated by {ctx.author} ({ctx.author.id})")

@bot.command(name='deactivate')
@is_admin()
async def deactivate_cmd(ctx):
    deactivate_bot()
    await ctx.send("🔒 Bot has been locked. Use `!active <license>` to unlock again.")

@bot.command(name='help')
async def help_cmd(ctx):
    p = _current_prefix()
    if not is_activated():
        embed = make_embed(
            title=f"🔒 {BOT_NAME} — Bot Locked",
            description=(
                f"This bot has **not been activated yet**.\n\n"
                f"**To activate:**\n"
                f"```{p}active <license_code>```\n\n"
                f"Only an admin can activate."
            ),
            color=COLOR_WARNING
        )
        await ctx.send(embed=embed)
        return
    embed = make_embed(
        title=f"🐳 {BOT_NAME} — Commands",
        description="Deploy and manage Docker-based VPS instances.",
        color=COLOR_PRIMARY
    )
    embed.add_field(
        name="🚀 Deploy & Manage",
        value=(
            f"`{p}deploy <os> <ram_mb> <cpu> <disk_gb>` — Create a VPS\n"
            f"`{p}vps` — List your VPS\n"
            f"`{p}info <id>` — Show VPS info\n"
            f"`{p}start <id>` / `{p}stop <id>` / `{p}restart <id>` — Power control\n"
            f"`{p}delete <id>` — Delete VPS\n"
            f"`{p}reinstall <id> [os]` — Reinstall OS\n"
        ),
        inline=False
    )
    embed.add_field(
        name="🔑 Access",
        value=(
            f"`{p}ssh <id>` — SSH credentials\n"
            f"`{p}sshx <id>` — Start sshx web SSH\n"
            f"`{p}tunnel <id>` — Start Cloudflare Tunnel\n"
            f"`{p}exec <id> <command>` — Execute command in VPS\n"
        ),
        inline=False
    )
    embed.add_field(
        name="🔌 Port Forwarding",
        value=(
            f"`{p}ports <id>` — List port forwards\n"
            f"`{p}addport <id> <cport> [hport]` — Add port forward\n"
            f"`{p}delport <port_id>` — Remove port forward\n"
        ),
        inline=False
    )
    embed.add_field(
        name="⚙️ Info",
        value=(
            f"`{p}os` — List available OS images\n"
            f"`{p}stats` — Bot statistics\n"
            f"`{p}ping` — Check bot latency\n"
        ),
        inline=False
    )
    embed.add_field(
        name="🛡️ Admin",
        value=(
            f"`{p}addadmin @user` — Add admin\n"
            f"`{p}removeadmin @user` — Remove admin\n"
            f"`{p}listadmins` — List admins\n"
            f"`{p}setprefix <prefix>` — Change prefix\n"
            f"`{p}free_deploy on|off` — Toggle public deploy\n"
            f"`{p}setlimit <n>` — Set per-user VPS limit\n"
            f"`{p}allvps` — List all VPS\n"
            f"`{p}cleanup` — Remove orphaned containers\n"
            f"`{p}deactivate` — Re-lock the bot\n"
        ),
        inline=False
    )
    await ctx.send(embed=embed)

@bot.command(name='ping')
async def ping_cmd(ctx):
    await ctx.send(f"🏓 Pong! `{round(bot.latency * 1000)}ms`")

@bot.command(name='os')
async def os_cmd(ctx):
    embed = make_embed(title="📀 Available OS Images", color=COLOR_INFO)
    for key, val in OS_IMAGES.items():
        embed.add_field(name=key, value=val['label'], inline=True)
    embed.set_footer(text=f"Use the key when deploying — e.g. {_current_prefix()}deploy ubuntu:22.04 2048 2 20")
    await ctx.send(embed=embed)

@bot.command(name='stats')
async def stats_cmd(ctx):
    conn = get_db()
    total = conn.execute('SELECT COUNT(*) FROM vps').fetchone()[0]
    running = conn.execute("SELECT COUNT(*) FROM vps WHERE status = 'running'").fetchone()[0]
    conn.close()
    embed = make_embed(title="📊 Bot Statistics", color=COLOR_INFO)
    embed.add_field(name="Total VPS", value=str(total))
    embed.add_field(name="Running", value=str(running))
    embed.add_field(name="Docker", value="✅ Connected" if docker_client else "❌ Offline")
    embed.add_field(name="Prefix", value=f"`{_current_prefix()}`")
    embed.add_field(name="Host IP", value=get_host_ip())
    embed.add_field(name="Version", value=f"v{BOT_VERSION}")
    await ctx.send(embed=embed)

@bot.command(name='deploy')
async def deploy_cmd(ctx, os_key: str, ram_mb: int, cpu: float, disk_gb: int):
    p = _current_prefix()
    if os_key not in OS_IMAGES:
        await ctx.send(f"❌ Unknown OS. Use `{p}os` to list available images.")
        return
    free_deploy = get_setting('free_deploy_enabled', '0') == '1'
    is_admin = is_admin_user(ctx.author.id)
    if not free_deploy and not is_admin:
        await ctx.send(f"❌ Public deploy is disabled. Only admins can deploy. Use `{p}free_deploy on` to enable.")
        return
    if ram_mb < 256 or ram_mb > 32768:
        await ctx.send("❌ RAM must be between 256 MB and 32768 MB.")
        return
    if cpu < 0.25 or cpu > 16:
        await ctx.send("❌ CPU must be between 0.25 and 16 cores.")
        return
    if disk_gb < 1 or disk_gb > 200:
        await ctx.send("❌ Disk must be between 1 GB and 200 GB.")
        return

    conn = get_db()
    user_vps = conn.execute('SELECT COUNT(*) FROM vps WHERE user_id = ?', (str(ctx.author.id),)).fetchone()[0]
    conn.close()
    max_vps = int(get_setting('max_vps_per_user', MAX_VPS_PER_USER))
    if not is_admin and user_vps >= max_vps:
        await ctx.send(f"❌ You have reached your limit of **{max_vps}** VPS. Delete one first.")
        return

    msg = await ctx.send("🔄 Pulling image and creating VPS... this may take a minute.")

    password = generate_password(16)
    container_name = f"vps-{sanitize_name(ctx.author.name)}-{secrets.token_hex(3)}"

    try:
        port = await allocate_host_port()
        result = await asyncio.to_thread(
            create_vps_container,
            container_name, os_key, ram_mb, cpu, port, password, SSHX_ENABLED, CLOUDFLARE_TUNNEL_TOKEN
        )
    except Exception as e:
        logger.exception("Deploy failed")
        await msg.edit(content=f"❌ Deploy failed: `{str(e)[:500]}`")
        return

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        '''INSERT INTO vps (user_id, container_id, container_name, ram_mb, cpu, disk_gb,
                            os_image, ssh_port, root_password, status, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)''',
        (str(ctx.author.id), result['container_id'], container_name, ram_mb, cpu, disk_gb,
         os_key, port, password, datetime.now().isoformat(),
         (datetime.now() + timedelta(days=DEFAULT_EXPIRY_DAYS)).isoformat())
    )
    vps_id = cur.lastrowid
    conn.commit()
    conn.close()

    host_ip = result['host_ip']
    embed = make_embed(title="✅ VPS Deployed Successfully", color=COLOR_SUCCESS)
    embed.add_field(name="🆔 ID", value=f"`{vps_id}`")
    embed.add_field(name="📛 Name", value=f"`{container_name}`")
    embed.add_field(name="💿 OS", value=OS_IMAGES[os_key]['label'])
    embed.add_field(name="🧠 RAM", value=f"{ram_mb} MB")
    embed.add_field(name="⚙️ CPU", value=f"{cpu} cores")
    embed.add_field(name="💾 Disk", value=f"{disk_gb} GB")
    embed.add_field(name="🔑 SSH", value=f"```ssh root@{host_ip} -p {port}```", inline=False)
    embed.add_field(name="🔐 Password", value=f"||`{password}`||", inline=False)
    embed.add_field(name="📡 Host IP", value=f"`{host_ip}`")
    embed.add_field(name="🌐 sshx", value=f"Run `{p}sshx {vps_id}` to get a web SSH link", inline=False)
    await msg.edit(content=None, embed=embed)

@bot.command(name='vps')
async def vps_list_cmd(ctx):
    conn = get_db()
    rows = conn.execute('SELECT * FROM vps WHERE user_id = ? ORDER BY id DESC', (str(ctx.author.id),)).fetchall()
    conn.close()
    if not rows:
        await ctx.send("You have no VPS.")
        return
    embed = make_embed(title=f"🖥️ Your VPS ({len(rows)})", color=COLOR_INFO)
    for row in rows[:15]:
        status = get_vps_container_status(row['container_id'])
        emoji = '🟢' if status == 'running' else '🔴'
        embed.add_field(
            name=f"{emoji} #{row['id']} — {row['container_name']}",
            value=f"OS: `{row['os_image']}` | RAM: {row['ram_mb']}MB | CPU: {row['cpu']} | Disk: {row['disk_gb']}GB\nStatus: `{status}`",
            inline=False
        )
    await ctx.send(embed=embed)

@bot.command(name='info')
async def info_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    status = get_vps_container_status(row['container_id'])
    embed = make_embed(title=f"🖥️ VPS #{row['id']}", color=COLOR_PRIMARY)
    embed.add_field(name="📛 Name", value=f"`{row['container_name']}`")
    embed.add_field(name="👤 Owner", value=f"<@{row['user_id']}>")
    embed.add_field(name="💿 OS", value=f"`{row['os_image']}`")
    embed.add_field(name="🧠 RAM", value=f"{row['ram_mb']} MB")
    embed.add_field(name="⚙️ CPU", value=f"{row['cpu']} cores")
    embed.add_field(name="💾 Disk", value=f"{row['disk_gb']} GB")
    embed.add_field(name="📊 Status", value=f"`{status}`")
    embed.add_field(name="🔌 SSH Port", value=f"`{row['ssh_port']}`")
    embed.add_field(name="🕐 Created", value=row['created_at'][:19])
    if row['expires_at']:
        embed.add_field(name="⏰ Expires", value=row['expires_at'][:19])
    await ctx.send(embed=embed)

@bot.command(name='ssh')
async def ssh_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    host_ip = get_host_ip()
    embed = make_embed(title=f"🔑 SSH Credentials — VPS #{vps_id}", color=COLOR_SUCCESS)
    embed.add_field(name="Host", value=f"`{host_ip}`")
    embed.add_field(name="Port", value=f"`{row['ssh_port']}`")
    embed.add_field(name="User", value="`root`")
    embed.add_field(name="Password", value=f"||`{row['root_password']}`||")
    embed.add_field(name="Command", value=f"```ssh root@{host_ip} -p {row['ssh_port']}```", inline=False)
    await ctx.send(embed=embed)

@bot.command(name='start')
async def start_cmd(ctx, vps_id: int):
    await _power_action(ctx, vps_id, 'start')

@bot.command(name='stop')
async def stop_cmd(ctx, vps_id: int):
    await _power_action(ctx, vps_id, 'stop')

@bot.command(name='restart')
async def restart_cmd(ctx, vps_id: int):
    await _power_action(ctx, vps_id, 'restart')

async def _power_action(ctx, vps_id, action):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    try:
        if action == 'start':
            await asyncio.to_thread(start_vps_container, row['container_id'])
        elif action == 'stop':
            await asyncio.to_thread(stop_vps_container, row['container_id'])
        elif action == 'restart':
            await asyncio.to_thread(restart_vps_container, row['container_id'])
        conn = get_db()
        new_status = 'running' if action in ('start', 'restart') else 'stopped'
        conn.execute('UPDATE vps SET status = ? WHERE id = ?', (new_status, vps_id))
        conn.commit()
        conn.close()
        await ctx.send(f"✅ **{action.capitalize()}ed** VPS #{vps_id}")
    except Exception as e:
        await ctx.send(f"❌ Failed: `{e}`")

@bot.command(name='delete')
async def delete_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    conn = get_db()
    ports = conn.execute('SELECT * FROM port_forwards WHERE vps_id = ?', (vps_id,)).fetchall()
    conn.close()
    for p in ports:
        if p['socat_container']:
            await asyncio.to_thread(remove_socat_forward, p['socat_container'])
    await asyncio.to_thread(delete_vps_container, row['container_id'])
    conn = get_db()
    conn.execute('DELETE FROM vps WHERE id = ?', (vps_id,))
    conn.execute('DELETE FROM port_forwards WHERE vps_id = ?', (vps_id,))
    conn.commit()
    conn.close()
    await ctx.send(f"🗑️ Deleted VPS #{vps_id} and associated port forwards.")

@bot.command(name='reinstall')
async def reinstall_cmd(ctx, vps_id: int, new_os: str = None):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    os_key = new_os or row['os_image']
    if os_key not in OS_IMAGES:
        await ctx.send(f"❌ Unknown OS. Use `{_current_prefix()}os`.")
        return
    msg = await ctx.send("♻️ Reinstalling... This may take a minute.")
    password = generate_password(16)
    port = row['ssh_port']
    container_name = row['container_name']
    conn = get_db()
    ports = conn.execute('SELECT * FROM port_forwards WHERE vps_id = ?', (vps_id,)).fetchall()
    conn.close()
    for p in ports:
        if p['socat_container']:
            await asyncio.to_thread(remove_socat_forward, p['socat_container'])
    await asyncio.to_thread(delete_vps_container, row['container_id'])
    try:
        result = await asyncio.to_thread(
            create_vps_container, container_name, os_key, row['ram_mb'], row['cpu'],
            port, password, SSHX_ENABLED, CLOUDFLARE_TUNNEL_TOKEN
        )
    except Exception as e:
        await msg.edit(content=f"❌ Reinstall failed: `{str(e)[:500]}`")
        return
    new_ip = get_container_ip(result['container_id'])
    if new_ip:
        for p in ports:
            try:
                sname = await asyncio.to_thread(
                    create_socat_forward, vps_id, p['host_port'], new_ip, p['container_port']
                )
                conn = get_db()
                conn.execute('UPDATE port_forwards SET socat_container = ? WHERE id = ?', (sname, p['id']))
                conn.commit()
                conn.close()
            except Exception as e:
                logger.warning(f"Could not recreate socat for port {p['host_port']}: {e}")
    conn = get_db()
    conn.execute(
        'UPDATE vps SET container_id=?, os_image=?, root_password=?, status=?, ssh_port=? WHERE id=?',
        (result['container_id'], os_key, password, 'running', port, vps_id)
    )
    conn.commit()
    conn.close()
    host_ip = get_host_ip()
    embed = make_embed(title=f"♻️ Reinstalled VPS #{vps_id}", color=COLOR_SUCCESS)
    embed.add_field(name="New OS", value=OS_IMAGES[os_key]['label'])
    embed.add_field(name="SSH", value=f"```ssh root@{host_ip} -p {port}```", inline=False)
    embed.add_field(name="New Password", value=f"||`{password}`||", inline=False)
    await msg.edit(content=None, embed=embed)

@bot.command(name='exec')
async def exec_cmd(ctx, vps_id: int, *, command: str):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    try:
        code, output = await asyncio.to_thread(exec_in_container, row['container_id'], command)
        if len(output) > 1800:
            output = output[:1800] + '\n... [truncated]'
        embed = make_embed(
            title=f"⚡ exec — VPS #{vps_id}",
            color=COLOR_PRIMARY if code == 0 else COLOR_ERROR
        )
        embed.add_field(name="Command", value=f"`{command[:300]}`", inline=False)
        embed.add_field(name="Exit Code", value=str(code))
        if output:
            embed.add_field(name="Output", value=f"```\n{output}\n```"[:1024], inline=False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ `{e}`")

@bot.command(name='sshx')
async def sshx_cmd(ctx, vps_id: int):
    if not SSHX_ENABLED:
        await ctx.send("❌ sshx is disabled on this bot.")
        return
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    msg = await ctx.send("🔄 Starting sshx...")
    try:
        code, out = await asyncio.to_thread(exec_in_container, row['container_id'], 'command -v sshx || echo MISSING')
        if 'MISSING' in out:
            await msg.edit(content="❌ sshx is not installed in this VPS. Try reinstalling or install manually.")
            return
        cmd = (
            'pkill -f "sshx" 2>/dev/null; sleep 1; '
            'rm -f /tmp/sshx.log; '
            'nohup sshx --name "vps-${HOSTNAME}" > /tmp/sshx.log 2>&1 < /dev/null & '
            'sleep 4; '
            'grep -oE "https://sshx\\.io/s/[A-Za-z0-9_-]+" /tmp/sshx.log | head -1'
        )
        code, out = await asyncio.to_thread(exec_in_container, row['container_id'], cmd, 20)
        url = ''
        for line in out.strip().splitlines():
            line = line.strip()
            if line.startswith('https://sshx.io/'):
                url = line
                break
        if not url:
            code, log_out = await asyncio.to_thread(exec_in_container, row['container_id'], 'cat /tmp/sshx.log 2>/dev/null | tail -20')
            await msg.edit(content=f"❌ Could not parse sshx URL. Log:\n```\n{log_out[-500:]}\n```")
            return
        conn = get_db()
        conn.execute('UPDATE vps SET sshx_url = ? WHERE id = ?', (url, vps_id))
        conn.commit()
        conn.close()
        embed = make_embed(title=f"🌐 sshx — VPS #{vps_id}", color=COLOR_SUCCESS)
        embed.add_field(name="Web SSH URL", value=url, inline=False)
        embed.add_field(name="Note", value="Open this URL in a browser for a web-based terminal.", inline=False)
        await msg.edit(content=None, embed=embed)
    except Exception as e:
        await msg.edit(content=f"❌ `{e}`")

@bot.command(name='tunnel')
async def tunnel_cmd(ctx, vps_id: int):
    if not CLOUDFLARE_TUNNEL_TOKEN:
        await ctx.send("❌ Cloudflare Tunnel not configured. Set `CLOUDFLARE_TUNNEL_TOKEN` in `.env`.")
        return
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    msg = await ctx.send("🔄 Starting Cloudflare Tunnel...")
    try:
        code, out = await asyncio.to_thread(exec_in_container, row['container_id'], 'command -v cloudflared || echo MISSING')
        if 'MISSING' in out:
            await msg.edit(content="❌ `cloudflared` is not installed in this VPS.")
            return
        cmd = (
            'pkill -f "cloudflared" 2>/dev/null; sleep 1; '
            'nohup cloudflared tunnel --no-autoupdate run --token-file /etc/cloudflared/tunnel-token '
            '> /tmp/cloudflared.log 2>&1 < /dev/null & '
            'sleep 3; echo STARTED'
        )
        await asyncio.to_thread(exec_in_container, row['container_id'], cmd, 15)
        embed = make_embed(title=f"🌩️ Cloudflare Tunnel — VPS #{vps_id}", color=COLOR_SUCCESS)
        embed.add_field(name="Status", value="✅ Tunnel process started")
        embed.add_field(name="Log", value="`/tmp/cloudflared.log` inside the container")
        embed.add_field(name="Next step", value="In Cloudflare Zero Trust → Tunnels → Public Hostname:\n"
                                               "Point it to `http://localhost:<port>` (e.g. `http://localhost:80`).", inline=False)
        await msg.edit(content=None, embed=embed)
    except Exception as e:
        await msg.edit(content=f"❌ `{e}`")

@bot.command(name='ports')
async def ports_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    conn = get_db()
    ports = conn.execute('SELECT * FROM port_forwards WHERE vps_id = ?', (vps_id,)).fetchall()
    conn.close()
    if not ports:
        await ctx.send(f"No port forwards. Use `{_current_prefix()}addport {vps_id} <container_port> [host_port]`.")
        return
    host_ip = get_host_ip()
    embed = make_embed(title=f"🔌 Port Forwards — VPS #{vps_id}", color=COLOR_INFO)
    for p in ports:
        embed.add_field(
            name=f"ID {p['id']} — {p['protocol'].upper()} {host_ip}:{p['host_port']} → container:{p['container_port']}",
            value=f"`{host_ip}:{p['host_port']}`",
            inline=False
        )
    await ctx.send(embed=embed)

@bot.command(name='addport')
async def addport_cmd(ctx, vps_id: int, container_port: int, host_port: int = None):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row:
        return
    if container_port < 1 or container_port > 65535:
        await ctx.send("❌ Invalid container port.")
        return
    if host_port is None:
        host_port = await allocate_host_port()
    elif host_port < 1 or host_port > 65535:
        await ctx.send("❌ Invalid host port.")
        return
    conn = get_db()
    conflict = conn.execute('SELECT 1 FROM port_forwards WHERE host_port = ?', (host_port,)).fetchone()
    conn.close()
    if conflict:
        await ctx.send(f"❌ Host port {host_port} is already in use.")
        return
    container_ip = get_container_ip(row['container_id'])
    if not container_ip:
        await ctx.send("❌ Could not determine container IP. Is the VPS running?")
        return
    try:
        sname = await asyncio.to_thread(create_socat_forward, vps_id, host_port, container_ip, container_port)
        conn = get_db()
        cur = conn.cursor()
        cur.execute(
            'INSERT INTO port_forwards (vps_id, container_port, host_port, protocol, socat_container, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (vps_id, container_port, host_port, 'tcp', sname, datetime.now().isoformat())
        )
        port_id = cur.lastrowid
        conn.commit()
        conn.close()
        host_ip = get_host_ip()
        await ctx.send(
            f"✅ Port forward added (ID {port_id}):\n"
            f"`{host_ip}:{host_port}` → `{container_ip}:{container_port}`"
        )
    except Exception as e:
        await ctx.send(f"❌ Failed: `{e}`")

@bot.command(name='delport')
async def delport_cmd(ctx, port_id: int):
    conn = get_db()
    p = conn.execute('SELECT * FROM port_forwards WHERE id = ?', (port_id,)).fetchone()
    conn.close()
    if not p:
        await ctx.send("❌ Port forward not found.")
        return
    conn = get_db()
    v = conn.execute('SELECT * FROM vps WHERE id = ?', (p['vps_id'],)).fetchone()
    conn.close()
    if not v:
        await ctx.send("❌ Associated VPS not found.")
        return
    if str(v['user_id']) != str(ctx.author.id) and not is_admin_user(ctx.author.id):
        await ctx.send("❌ Not your VPS.")
        return
    if p['socat_container']:
        await asyncio.to_thread(remove_socat_forward, p['socat_container'])
    conn = get_db()
    conn.execute('DELETE FROM port_forwards WHERE id = ?', (port_id,))
    conn.commit()
    conn.close()
    await ctx.send(f"✅ Removed port forward #{port_id}")

@bot.command(name='addadmin')
@is_admin()
async def addadmin_cmd(ctx, user: discord.User):
    conn = get_db()
    conn.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (str(user.id),))
    conn.commit()
    conn.close()
    await ctx.send(f"✅ {user.mention} is now an admin.")

@bot.command(name='removeadmin')
@is_admin()
async def removeadmin_cmd(ctx, user: discord.User):
    if str(user.id) == str(MAIN_ADMIN_ID):
        await ctx.send("❌ Cannot remove the main admin.")
        return
    conn = get_db()
    conn.execute('DELETE FROM admins WHERE user_id = ?', (str(user.id),))
    conn.commit()
    conn.close()
    await ctx.send(f"✅ Removed admin {user.mention}.")

@bot.command(name='listadmins')
@is_admin()
async def listadmins_cmd(ctx):
    conn = get_db()
    rows = conn.execute('SELECT user_id FROM admins').fetchall()
    conn.close()
    if not rows:
        await ctx.send("No admins configured.")
        return
    mentions = [f"<@{r['user_id']}>" for r in rows]
    await ctx.send("Admins: " + ", ".join(mentions))

@bot.command(name='setprefix')
@is_admin()
async def setprefix_cmd(ctx, new_prefix: str):
    if len(new_prefix) > 5 or any(c.isspace() for c in new_prefix):
        await ctx.send("❌ Invalid prefix. Must be 1-5 chars, no spaces.")
        return
    if new_prefix.startswith('/'):
        await ctx.send("❌ Slash-style prefixes are not allowed.")
        return
    set_setting('bot_prefix', new_prefix)
    await ctx.send(f"✅ Prefix set to `{new_prefix}`")

@bot.command(name='free_deploy')
@is_admin()
async def free_deploy_cmd(ctx, state: str):
    if state.lower() not in ('on', 'off'):
        await ctx.send(f"Usage: `{_current_prefix()}free_deploy on|off`")
        return
    set_setting('free_deploy_enabled', '1' if state.lower() == 'on' else '0')
    await ctx.send(f"✅ Public deploy: **{'ENABLED' if state.lower() == 'on' else 'DISABLED'}**")

@bot.command(name='setlimit')
@is_admin()
async def setlimit_cmd(ctx, limit: int):
    if limit < 0:
        await ctx.send("❌ Limit cannot be negative.")
        return
    set_setting('max_vps_per_user', str(limit))
    await ctx.send(f"✅ Per-user VPS limit set to **{limit}**")

@bot.command(name='allvps')
@is_admin()
async def allvps_cmd(ctx):
    conn = get_db()
    rows = conn.execute('SELECT * FROM vps ORDER BY id DESC').fetchall()
    conn.close()
    if not rows:
        await ctx.send("No VPS deployed.")
        return
    embed = make_embed(title=f"🛡️ All VPS ({len(rows)})", color=COLOR_PRIMARY)
    for r in rows[:25]:
        embed.add_field(
            name=f"#{r['id']} — {r['container_name']}",
            value=f"Owner: <@{r['user_id']}> | OS: `{r['os_image']}` | Status: `{r['status']}`",
            inline=False
        )
    if len(rows) > 25:
        embed.set_footer(text=f"Showing 25 of {len(rows)}")
    await ctx.send(embed=embed)

@bot.command(name='cleanup')
@is_admin()
async def cleanup_cmd(ctx):
    if not docker_client:
        await ctx.send("❌ Docker not available.")
        return
    conn = get_db()
    db_ids = {row['container_id'] for row in conn.execute('SELECT container_id FROM vps').fetchall() if row['container_id']}
    db_socats = {row['socat_container'] for row in conn.execute('SELECT socat_container FROM port_forwards').fetchall() if row['socat_container']}
    conn.close()
    removed = 0
    for c in docker_client.containers.list(all=True):
        name = c.name
        if name.startswith('vps-') and c.id not in db_ids:
            try:
                c.remove(force=True)
                removed += 1
            except Exception:
                pass
        elif name.startswith('socat-') and name not in db_socats:
            try:
                c.remove(force=True)
                removed += 1
            except Exception:
                pass
    await ctx.send(f"✅ Cleanup complete. Removed **{removed}** orphaned containers.")

# ═══════════════════════════════════════════════════════════════════════════
# ERROR HANDLING
# ═══════════════════════════════════════════════════════════════════════════

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, NotActivated):
        p = _current_prefix()
        embed = make_embed(
            title="🔒 Bot is Locked",
            description=(
                f"This bot has **not been activated yet**.\n\n"
                f"An admin needs to run:\n"
                f"```{p}active <license_code>```\n"
                f"Once activated, all commands will be available."
            ),
            color=COLOR_WARNING
        )
        await ctx.send(embed=embed)
        return
    if isinstance(error, commands.CheckFailure):
        await ctx.send("❌ You don't have permission to use this command.")
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"❌ Missing argument: `{error.param.name}`. Use `{_current_prefix()}help`.")
    elif isinstance(error, commands.BadArgument):
        await ctx.send(f"❌ Invalid argument: `{error}`")
    elif isinstance(error, commands.CommandNotFound):
        pass
    else:
        logger.error(f"Command error: {error}", exc_info=True)
        await ctx.send(f"❌ An error occurred: `{str(error)[:200]}`")

# ═══════════════════════════════════════════════════════════════════════════
# BACKGROUND TASKS
# ═══════════════════════════════════════════════════════════════════════════

@tasks.loop(minutes=5)
async def sync_status_task():
    if not docker_client:
        return
    conn = get_db()
    rows = conn.execute('SELECT id, container_id, status FROM vps').fetchall()
    for r in rows:
        real = get_vps_container_status(r['container_id'])
        if real in ('running', 'exited', 'paused', 'restarting', 'created') and real != r['status']:
            conn.execute('UPDATE vps SET status = ? WHERE id = ?', (real, r['id']))
    conn.commit()
    conn.close()

@tasks.loop(minutes=30)
async def expiry_check_task():
    now = datetime.now()
    conn = get_db()
    rows = conn.execute("SELECT id, expires_at FROM vps WHERE expires_at IS NOT NULL AND suspended = 0").fetchall()
    for r in rows:
        try:
            if datetime.fromisoformat(r['expires_at']) < now:
                conn.execute('UPDATE vps SET suspended = 1 WHERE id = ?', (r['id'],))
        except Exception:
            pass
    conn.commit()
    conn.close()

@bot.event
async def on_ready():
    logger.info(f"✅ {bot.user} is online")
    logger.info(f"   Prefix: {_current_prefix()}")
    logger.info(f"   Docker: {'✅' if docker_client else '❌'}")
    logger.info(f"   Activated: {'✅ YES' if is_activated() else '❌ NO (waiting for !active)'}")

    if is_activated():
        await bot.change_presence(activity=discord.Game(name=f"{_current_prefix()}help | Docker VPS"))
    else:
        await bot.change_presence(activity=discord.Game(name="🔒 Not activated | !active"))

    if not sync_status_task.is_running():
        sync_status_task.start()
    if not expiry_check_task.is_running():
        expiry_check_task.start()

# ═══════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════

def main():
    if not DISCORD_TOKEN:
        logger.error("❌ DISCORD_TOKEN is not set in .env")
        return
    if MAIN_ADMIN_ID == 0:
        logger.warning("⚠️  MAIN_ADMIN_ID is not set! Nobody will be able to activate the bot.")
        logger.warning("   Set MAIN_ADMIN_ID in .env to your Discord user ID.")
    bot.run(DISCORD_TOKEN)

if __name__ == '__main__':
    main()
