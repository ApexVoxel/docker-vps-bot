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
BOT_NAME = os.getenv('BOT_NAME', 'BlazeNode VPS Manager')
BOT_VERSION = os.getenv('BOT_VERSION', '2.0')
PREFIX = os.getenv('BOT_PREFIX', os.getenv('PREFIX', '!')).strip() or '!'
MAIN_ADMIN_ID = int(os.getenv('MAIN_ADMIN_ID', '0'))
HOST_IP = os.getenv('HOST_IP', '').strip()

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
VPS_DB_PATH = os.path.abspath(os.getenv('VPS_DB_PATH', os.path.join(BOT_DIR, 'docker_vps.db')))

# Activation
LICENSE_CODE = os.getenv('BOT_LICENSE_CODE', 'ᴍʀ.ʙᴏᴏᴍʙᴀꜱᴋɪᴛ-licence-28372719282828')
BOT_THUMBNAIL_URL = os.getenv('BOT_THUMBNAIL_URL', '').strip()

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
        raise RuntimeError("Docker daemon is not available.")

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
# VPS SETUP SCRIPT (FIXED: sshx + sshd repair)
# ═══════════════════════════════════════════════════════════════════════════

VPS_SETUP_SCRIPT = r'''#!/bin/sh
set -e

echo "[vps-setup] Starting setup..."

install_pkgs() {
    if command -v apt-get >/dev/null 2>&1; then
        echo "[vps-setup] apt-get detected"
        export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq || true
        apt-get install -y -qq openssh-server curl ca-certificates procps iproute2 iputils-ping dnsutils net-tools nano vim sudo bash tar gzip 2>/dev/null || true
    elif command -v apk >/dev/null 2>&1; then
        echo "[vps-setup] apk detected"
        apk add --no-cache openssh shadow curl ca-certificates procps iproute2 iputils bind-tools net-tools nano vim sudo bash tar gzip 2>/dev/null || true
    elif command -v dnf >/dev/null 2>&1; then
        echo "[vps-setup] dnf detected"
        dnf install -y -q openssh-server curl ca-certificates procps iproute iputils bind-utils net-tools nano vim sudo tar gzip 2>/dev/null || true
    elif command -v yum >/dev/null 2>&1; then
        echo "[vps-setup] yum detected"
        yum install -y -q openssh-server curl ca-certificates procps iproute iputils bind-utils net-tools nano vim sudo tar gzip 2>/dev/null || true
    fi
}

install_pkgs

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

# Install sshx using official installer
if [ "$INSTALL_SSHX" = "true" ]; then
    echo "[vps-setup] Installing sshx via official installer..."
    (curl -sSf https://sshx.io/get | sh) || {
        echo "[vps-setup] Official installer failed, trying direct download..."
        ARCH=$(uname -m)
        case "$ARCH" in
            x86_64) SSHX_ARCH="x86_64" ;;
            aarch64|arm64) SSHX_ARCH="aarch64" ;;
            armv7l) SSHX_ARCH="armv7" ;;
            *) SSHX_ARCH="" ;;
        esac
        if [ -n "$SSHX_ARCH" ]; then
            curl -fsSL "https://s3.amazonaws.com/sshx/${SSHX_ARCH}/sshx" -o /usr/local/bin/sshx 2>/dev/null && chmod +x /usr/local/bin/sshx && echo "[vps-setup] sshx direct install OK" || echo "[vps-setup] sshx direct install FAILED"
        fi
    }
    if command -v sshx >/dev/null 2>&1; then
        echo "[vps-setup] sshx installed at $(command -v sshx)"
    else
        echo "[vps-setup] sshx NOT installed"
    fi
fi

# Install Cloudflare tunnel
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

echo "[vps-setup] Starting sshd in background..."
/usr/sbin/sshd -e || true
echo "[vps-setup] Setup complete. Keeping container alive..."
# Keep container running so sshd stays alive
exec tail -f /dev/null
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

    time.sleep(5)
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
    # Ensure sshd is running inside
    time.sleep(2)
    try:
        c.reload()
        if c.status == 'running':
            c.exec_run(['/bin/sh', '-c', 'pgrep -x sshd >/dev/null 2>&1 || (mkdir -p /run/sshd && /usr/sbin/sshd)'], detach=False)
    except Exception as e:
        logger.warning(f"Could not ensure sshd after start: {e}")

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
    time.sleep(2)
    try:
        c.reload()
        if c.status == 'running':
            c.exec_run(['/bin/sh', '-c', 'pgrep -x sshd >/dev/null 2>&1 || (mkdir -p /run/sshd && /usr/sbin/sshd)'], detach=False)
    except Exception as e:
        logger.warning(f"Could not ensure sshd after restart: {e}")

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

def ensure_sshd_running(container_id: str) -> Tuple[bool, str]:
    """Check and repair sshd inside a container."""
    c = get_vps_container(container_id)
    if not c:
        return False, "Container not found"
    c.reload()
    if c.status != 'running':
        return False, "Container is not running"
    # Check sshd process
    r = c.exec_run(['/bin/sh', '-c', 'pgrep -x sshd >/dev/null 2>&1 && echo UP || echo DOWN'], demux=False)
    out = r.output.decode('utf-8', errors='replace').strip() if r.output else ''
    if 'UP' in out:
        return True, "sshd already running"
    # Try to repair
    repair_cmd = '''
    mkdir -p /run/sshd /var/run/sshd
    if ! command -v sshd >/dev/null 2>&1; then
        if command -v apt-get >/dev/null 2>&1; then
            DEBIAN_FRONTEND=noninteractive apt-get update -qq && apt-get install -y -qq openssh-server
        elif command -v apk >/dev/null 2>&1; then
            apk add --no-cache openssh
        elif command -v dnf >/dev/null 2>&1; then
            dnf install -y -q openssh-server
        elif command -v yum >/dev/null 2>&1; then
            yum install -y -q openssh-server
        fi
    fi
    /usr/sbin/sshd 2>&1 || true
    sleep 1
    pgrep -x sshd >/dev/null 2>&1 && echo FIXED || echo FAILED
    '''
    r = c.exec_run(['/bin/sh', '-c', repair_cmd], demux=False)
    out = r.output.decode('utf-8', errors='replace').strip() if r.output else ''
    if 'FIXED' in out:
        return True, "sshd started successfully"
    return False, out[-300:]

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
# EMBED HELPER (safe thumbnail)
# ═══════════════════════════════════════════════════════════════════════════

def make_embed(*, title=None, description=None, color=None, **kwargs):
    embed = discord.Embed(title=title, description=description, color=color, **kwargs)
    if BOT_THUMBNAIL_URL and BOT_THUMBNAIL_URL.startswith(('http://', 'https://')):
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
# MANAGE VIEW (Buttons)
# ═══════════════════════════════════════════════════════════════════════════

class ManageView(discord.ui.View):
    def __init__(self, vps_id: int, owner_id: str, allow_admin: bool = False):
        super().__init__(timeout=600)
        self.vps_id = vps_id
        self.owner_id = owner_id
        self.allow_admin = allow_admin

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) == self.owner_id:
            return True
        if self.allow_admin and is_admin_user(interaction.user.id):
            return True
        await interaction.response.send_message("❌ You don't own this VPS.", ephemeral=True)
        return False

    async def _get_row(self):
        conn = get_db()
        row = conn.execute('SELECT * FROM vps WHERE id = ?', (self.vps_id,)).fetchone()
        conn.close()
        return row

    async def _build_embed(self):
        row = await self._get_row()
        if not row:
            return make_embed(title="❌ VPS Not Found", color=COLOR_ERROR), None
        status = get_vps_container_status(row['container_id'])
        host_ip = get_host_ip()
        emoji = '🟢' if status == 'running' else '🔴'
        embed = make_embed(title=f"🛠️ Manage VPS #{row['id']}", color=COLOR_PRIMARY)
        embed.add_field(name="📛 Name", value=f"`{row['container_name']}`", inline=True)
        embed.add_field(name="📊 Status", value=f"{emoji} `{status}`", inline=True)
        embed.add_field(name="💿 OS", value=f"`{row['os_image']}`", inline=True)
        embed.add_field(name="🧠 RAM", value=f"{row['ram_mb']} MB", inline=True)
        embed.add_field(name="⚙️ CPU", value=f"{row['cpu']} cores", inline=True)
        embed.add_field(name="💾 Disk", value=f"{row['disk_gb']} GB", inline=True)
        embed.add_field(name="🔌 SSH Port", value=f"`{row['ssh_port']}`", inline=True)
        embed.add_field(name="📡 Host IP", value=f"`{host_ip}`", inline=True)
        embed.add_field(name="🕐 Created", value=row['created_at'][:19], inline=True)
        if row['sshx_url']:
            embed.add_field(name="🌐 Last sshx URL", value=row['sshx_url'], inline=False)
        embed.set_footer(text=f"VPS ID: {row['id']}")
        return embed, row

    async def _refresh(self, interaction: discord.Interaction):
        embed, _ = await self._build_embed()
        try:
            await interaction.response.edit_message(embed=embed, view=self)
        except Exception:
            pass

    @discord.ui.button(label="Start", style=discord.ButtonStyle.success, emoji="▶️", row=0)
    async def btn_start(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        row = await self._get_row()
        if not row:
            return
        try:
            await asyncio.to_thread(start_vps_container, row['container_id'])
            conn = get_db()
            conn.execute('UPDATE vps SET status = ? WHERE id = ?', ('running', self.vps_id))
            conn.commit()
            conn.close()
            await interaction.followup.send(f"✅ Started VPS #{self.vps_id}", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ Start failed: `{str(e)[:200]}`", ephemeral=True)
        await self._refresh(interaction)

    @discord.ui.button(label="Stop", style=discord.ButtonStyle.danger, emoji="⏹️", row=0)
    async def btn_stop(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        row = await self._get_row()
        if not row:
            return
        try:
            await asyncio.to_thread(stop_vps_container, row['container_id'])
            conn = get_db()
            conn.execute('UPDATE vps SET status = ? WHERE id = ?', ('stopped', self.vps_id))
            conn.commit()
            conn.close()
            await interaction.followup.send(f"⏹️ Stopped VPS #{self.vps_id}", ephemeral=True)
        except Exception as e:
            await interaction.followup.send
