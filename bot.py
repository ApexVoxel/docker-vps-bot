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
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from dotenv import load_dotenv

load_dotenv()

# Configuration
DISCORD_TOKEN = os.getenv('DISCORD_TOKEN')
BOT_NAME = os.getenv('BOT_NAME', 'BlazeNode VPS Manager')
BOT_VERSION = os.getenv('BOT_VERSION', '2.0')
PREFIX = os.getenv('BOT_PREFIX', os.getenv('PREFIX', '!')).strip() or '!'
MAIN_ADMIN_ID = int(os.getenv('MAIN_ADMIN_ID', '0'))
HOST_IP = os.getenv('HOST_IP', '').strip()

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
VPS_DB_PATH = os.path.abspath(os.getenv('VPS_DB_PATH', os.path.join(BOT_DIR, 'docker_vps.db')))

LICENSE_CODE = os.getenv('BOT_LICENSE_CODE', 'ᴍʀ.ʙᴏᴏᴍʙᴀꜱᴋɪᴛ-licence-28372719282828')
BOT_THUMBNAIL_URL = os.getenv('BOT_THUMBNAIL_URL', '').strip()

MAX_VPS_PER_USER = int(os.getenv('MAX_VPS_PER_USER', '2'))
DEFAULT_RAM_MB = int(os.getenv('DEFAULT_RAM_MB', '1024'))
DEFAULT_CPU = float(os.getenv('DEFAULT_CPU', '1.0'))
DEFAULT_DISK_GB = int(os.getenv('DEFAULT_DISK_GB', '10'))
PORT_RANGE_START = int(os.getenv('PORT_RANGE_START', '20000'))
PORT_RANGE_END = int(os.getenv('PORT_RANGE_END', '50000'))
DEFAULT_EXPIRY_DAYS = int(os.getenv('DEFAULT_EXPIRY_DAYS', '30'))
CLOUDFLARE_TUNNEL_TOKEN = os.getenv('CLOUDFLARE_TUNNEL_TOKEN', '').strip()
SSHX_ENABLED = os.getenv('SSHX_ENABLED', 'true').strip().lower() in ('1', 'true', 'yes', 'on')

OS_IMAGES = {
    'ubuntu:22.04': {'image': 'ubuntu:22.04', 'label': 'Ubuntu 22.04 LTS'},
    'ubuntu:24.04': {'image': 'ubuntu:24.04', 'label': 'Ubuntu 24.04 LTS'},
    'debian:11': {'image': 'debian:11', 'label': 'Debian 11'},
    'debian:12': {'image': 'debian:12', 'label': 'Debian 12'},
    'alpine:3.19': {'image': 'alpine:3.19', 'label': 'Alpine 3.19'},
    'alpine:3.20': {'image': 'alpine:3.20', 'label': 'Alpine 3.20'},
    'rockylinux:9': {'image': 'rockylinux:9', 'label': 'Rocky Linux 9'},
    'almalinux:9': {'image': 'almalinux:9', 'label': 'AlmaLinux 9'},
    'centos:stream9': {'image': 'quay.io/centos/centos:stream9', 'label': 'CentOS Stream 9'},
}

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s', handlers=[logging.FileHandler('bot.log'), logging.StreamHandler()])
logger = logging.getLogger('docker_vps_bot')

try:
    docker_client = docker.from_env()
    docker_client.ping()
    logger.info("✅ Docker daemon connected")
except Exception as e:
    docker_client = None
    logger.error(f"❌ Docker daemon connection failed: {e}")

def get_db():
    conn = sqlite3.connect(VPS_DB_PATH, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('CREATE TABLE IF NOT EXISTS admins (user_id TEXT PRIMARY KEY)')
    cur.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    cur.execute('CREATE TABLE IF NOT EXISTS vps (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, container_id TEXT, container_name TEXT UNIQUE NOT NULL, ram_mb INTEGER NOT NULL, cpu REAL NOT NULL, disk_gb INTEGER NOT NULL, os_image TEXT NOT NULL, ssh_port INTEGER, root_password TEXT, status TEXT DEFAULT "stopped", created_at TEXT NOT NULL, expires_at TEXT, sshx_url TEXT, suspended INTEGER DEFAULT 0)')
    cur.execute('CREATE TABLE IF NOT EXISTS port_forwards (id INTEGER PRIMARY KEY AUTOINCREMENT, vps_id INTEGER NOT NULL, container_port INTEGER NOT NULL, host_port INTEGER NOT NULL, protocol TEXT DEFAULT "tcp", socat_container TEXT, created_at TEXT NOT NULL)')
    for k, v in {'free_deploy_enabled': '0', 'max_vps_per_user': str(MAX_VPS_PER_USER), 'bot_prefix': PREFIX, 'activated': '0'}.items():
        cur.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (k, v))
    if MAIN_ADMIN_ID:
        cur.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (str(MAIN_ADMIN_ID),))
    conn.commit()
    conn.close()

init_db()

def get_setting(key, default=None):
    conn = get_db()
    row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    conn.close()
    return row[0] if row else default

def set_setting(key, value):
    conn = get_db()
    conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (key, str(value)))
    conn.commit()
    conn.close()

class NotActivated(commands.CheckFailure):
    pass

def is_activated():
    return get_setting('activated', '0') == '1'

def activate_bot():
    set_setting('activated', '1')
    logger.info("🔓 Bot activated successfully")

def generate_password(length=16):
    charset = string.ascii_letters + string.digits + "!@#$%^&*"
    return ''.join(secrets.choice(charset) for _ in range(length))

def sanitize_name(name):
    name = re.sub(r'[^a-zA-Z0-9-]', '-', name.lower()).strip('-')[:40]
    return name or 'vps'

_cached_host_ip = None
def get_host_ip():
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
    _cached_host_ip = '127.0.0.1'
    return _cached_host_ip

def is_admin_user(user_id):
    uid = str(user_id)
    if uid == str(MAIN_ADMIN_ID):
        return True
    conn = get_db()
    row = conn.execute('SELECT 1 FROM admins WHERE user_id = ?', (uid,)).fetchone()
    conn.close()
    return bool(row)

# VPS Setup Script with fixed sshx and sshd
VPS_SETUP_SCRIPT = r'''#!/bin/sh
set -e
echo "[vps-setup] Starting..."
if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || true
    apt-get install -y -qq openssh-server curl ca-certificates procps iproute2 iputils-ping dnsutils net-tools nano vim sudo bash tar gzip 2>/dev/null || true
elif command -v apk >/dev/null 2>&1; then
    apk add --no-cache openssh shadow curl ca-certificates procps iproute2 iputils bind-tools net-tools nano vim sudo bash tar gzip 2>/dev/null || true
elif command -v dnf >/dev/null 2>&1; then
    dnf install -y -q openssh-server curl ca-certificates procps iproute iputils bind-utils net-tools nano vim sudo tar gzip 2>/dev/null || true
fi

mkdir -p /var/run/sshd /run/sshd /etc/ssh/sshd_config.d
echo "root:${ROOT_PASSWORD}" | chpasswd || true
ssh-keygen -A || true
[ -f /etc/ssh/sshd_config ] && sed -i 's/^#*PermitRootLogin.*/PermitRootLogin yes/; s/^#*PasswordAuthentication.*/PasswordAuthentication yes/; s/^#*PubkeyAuthentication.*/PubkeyAuthentication yes/; s/^#*UsePAM.*/UsePAM yes/' /etc/ssh/sshd_config || true

cat > /etc/ssh/sshd_config.d/00-vps.conf <<'SSHEOF'
Port 22
ListenAddress 0.0.0.0
PasswordAuthentication yes
PermitRootLogin yes
PubkeyAuthentication yes
UsePAM yes
SSHEOF

grep -q "^Include /etc/ssh/sshd_config.d" /etc/ssh/sshd_config 2>/dev/null || echo "Include /etc/ssh/sshd_config.d/*.conf" >> /etc/ssh/sshd_config

if [ "$INSTALL_SSHX" = "true" ]; then
    echo "[vps-setup] Installing sshx..."
    curl -sSf https://sshx.io/get | sh || {
        ARCH=$(uname -m)
        case "$ARCH" in x86_64) A=x86_64;; aarch64|arm64) A=aarch64;; *) A="";; esac
        [ -n "$A" ] && curl -fsSL "https://s3.amazonaws.com/sshx/${A}/sshx" -o /usr/local/bin/sshx && chmod +x /usr/local/bin/sshx
    }
fi

if [ -n "$CF_TOKEN" ]; then
    ARCH=$(uname -m)
    case "$ARCH" in x86_64|amd64) A=amd64;; aarch64|arm64) A=arm64;; armv7l) A=arm;; *) A="";; esac
    [ -n "$A" ] && curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${A}" -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared
    mkdir -p /etc/cloudflared
    echo "$CF_TOKEN" > /etc/cloudflared/tunnel-token
    chmod 0600 /etc/cloudflared/tunnel-token
fi

/usr/sbin/sshd -e || true
exec tail -f /dev/null
'''
_VPS_SETUP_B64 = base64.b64encode(VPS_SETUP_SCRIPT.encode()).decode()

def get_vps_container(container_id):
    if not docker_client:
        return None
    try:
        return docker_client.containers.get(container_id)
    except docker.errors.NotFound:
        return None
    except Exception:
        return None

def get_vps_container_status(container_id):
    c = get_vps_container(container_id)
    if not c: return 'deleted'
    try:
        c.reload()
        return c.status
    except Exception: return 'unknown'

def ensure_sshd(container_id):
    c = get_vps_container(container_id)
    if not c: return False, "Container not found"
    c.reload()
    if c.status != 'running': return False, "Container not running"
    r = c.exec_run(['/bin/sh', '-c', 'pgrep -x sshd >/dev/null 2>&1 && echo UP || echo DOWN'], demux=False)
    if 'UP' in (r.output.decode(errors='replace') if r.output else ''):
        return True, "sshd running"
    repair = '''mkdir -p /run/sshd /var/run/sshd
if ! command -v sshd >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then DEBIAN_FRONTEND=noninteractive apt-get update -qq && apt-get install -y -qq openssh-server;
    elif command -v apk >/dev/null 2>&1; then apk add --no-cache openssh;
    elif command -v dnf >/dev/null 2>&1; then dnf install -y -q openssh-server;
    fi
fi
/usr/sbin/sshd 2>&1 || true
sleep 1
pgrep -x sshd >/dev/null 2>&1 && echo FIXED || echo FAILED'''
    r = c.exec_run(['/bin/sh', '-c', repair], demux=False)
    out = r.output.decode(errors='replace') if r.output else ''
    return ('FIXED' in out), out[-300:]

def start_vps_container(container_id):
    c = get_vps_container(container_id)
    if not c: raise RuntimeError("Not found")
    c.start()
    time.sleep(2)
    ensure_sshd(container_id)

def stop_vps_container(container_id):
    c = get_vps_container(container_id)
    if not c: raise RuntimeError("Not found")
    c.stop(timeout=15)

def restart_vps_container(container_id):
    c = get_vps_container(container_id)
    if not c: raise RuntimeError("Not found")
    c.restart(timeout=15)
    time.sleep(2)
    ensure_sshd(container_id)

def delete_vps_container(container_id):
    c = get_vps_container(container_id)
    if c:
        try: c.remove(force=True)
        except Exception: pass

def exec_in_container(container_id, cmd, timeout=60):
    c = get_vps_container(container_id)
    if not c: raise RuntimeError("Not found")
    c.reload()
    if c.status != 'running': raise RuntimeError("Not running")
    r = c.exec_run(['/bin/sh', '-c', cmd], demux=False)
    return r.exit_code, (r.output.decode(errors='replace') if r.output else '')

def get_container_ip(container_id):
    c = get_vps_container(container_id)
    if not c: return None
    c.reload()
    try:
        for net, info in c.attrs['NetworkSettings']['Networks'].items():
            if info.get('IPAddress'): return info['IPAddress']
    except Exception: pass
    return None

async def allocate_host_port():
    conn = get_db()
    used = {r[0] for r in conn.execute('SELECT host_port FROM port_forwards').fetchall()}
    used |= {r[0] for r in conn.execute('SELECT ssh_port FROM vps WHERE ssh_port IS NOT NULL').fetchall()}
    conn.close()
    for _ in range(500):
        p = secrets.randbelow(PORT_RANGE_END - PORT_RANGE_START) + PORT_RANGE_START
        if p not in used: return p
    raise RuntimeError("No ports")

def create_vps_container(container_name, os_image, ram_mb, cpu, ssh_port, root_password, install_sshx=True, cf_token=''):
    if not docker_client: raise RuntimeError("Docker unavailable")
    cfg = OS_IMAGES.get(os_image)
    if not cfg: raise RuntimeError("Invalid OS")
    try: docker_client.images.get(cfg['image'])
    except docker.errors.ImageNotFound: docker_client.images.pull(cfg['image'])
    env = {'ROOT_PASSWORD': root_password, 'INSTALL_SSHX': 'true' if install_sshx else 'false', 'CF_TOKEN': cf_token or '', 'SETUP_SCRIPT_B64': _VPS_SETUP_B64}
    c = docker_client.containers.run(
        image=cfg['image'], name=container_name,
        command=['/bin/sh', '-c', 'echo "$SETUP_SCRIPT_B64" | base64 -d > /tmp/setup.sh && /bin/sh /tmp/setup.sh'],
        environment=env, ports={'22/tcp': ssh_port},
        mem_limit=int(ram_mb)*1024*1024, nano_cpus=int(float(cpu)*1e9),
        detach=True, restart_policy={'Name': 'unless-stopped'}, hostname=container_name, init=True
    )
    time.sleep(5)
    c.reload()
    if c.status != 'running':
        logs = c.logs(tail=30).decode(errors='replace') if c.logs() else ''
        c.remove(force=True)
        raise RuntimeError(f"Container failed: {logs[-1000:]}")
    return {'container_id': c.id, 'container_name': container_name, 'ssh_port': ssh_port, 'host_ip': get_host_ip()}

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix=lambda b,m: get_setting('bot_prefix', PREFIX), intents=intents, help_command=None, status=discord.Status.online)

COLOR_PRIMARY, COLOR_SUCCESS, COLOR_ERROR, COLOR_WARNING, COLOR_INFO = 0x2c3e50, 0x27ae60, 0xe74c3c, 0xf39c12, 0x3498db

def make_embed(*, title=None, description=None, color=None, **kwargs):
    e = discord.Embed(title=title, description=description, color=color, **kwargs)
    if BOT_THUMBNAIL_URL and BOT_THUMBNAIL_URL.startswith(('http://','https://')):
        try: e.set_thumbnail(url=BOT_THUMBNAIL_URL)
        except Exception: pass
    return e

@bot.check
async def globally_activated(ctx):
    if is_activated(): return True
    if ctx.command and ctx.command.name in {'active', 'help', 'ping', 'stats'}: return True
    raise NotActivated()

def is_admin():
    async def pred(ctx):
        if is_admin_user(ctx.author.id): return True
        raise commands.CheckFailure("Admin only")
    return commands.check(pred)

async def _get_vps_checked(ctx, vps_id, allow_admin=False):
    conn = get_db()
    row = conn.execute('SELECT * FROM vps WHERE id = ?', (vps_id,)).fetchone()
    conn.close()
    if not row: await ctx.send(f"❌ VPS #{vps_id} not found."); return None
    if str(row['user_id']) != str(ctx.author.id) and not (allow_admin and is_admin_user(ctx.author.id)):
        await ctx.send("❌ Not your VPS."); return None
    return row

# Manage View with Buttons
class ManageView(discord.ui.View):
    def __init__(self, vps_id, owner_id):
        super().__init__(timeout=600)
        self.vps_id, self.owner_id = vps_id, owner_id
    async def interaction_check(self, interaction):
        if str(interaction.user.id) == self.owner_id or is_admin_user(interaction.user.id): return True
        await interaction.response.send_message("❌ Not yours", ephemeral=True); return False
    async def _get_row(self):
        conn = get_db(); row = conn.execute('SELECT * FROM vps WHERE id = ?', (self.vps_id,)).fetchone(); conn.close(); return row
    async def _refresh(self, interaction):
        row = await self._get_row()
        if not row: return
        status = get_vps_container_status(row['container_id'])
        e = make_embed(title=f"🛠️ Manage VPS #{self.vps_id}", color=COLOR_PRIMARY)
        e.add_field(name="Status", value=f"`{status}`", inline=True)
        e.add_field(name="OS", value=f"`{row['os_image']}`", inline=True)
        e.add_field(name="SSH Port", value=f"`{row['ssh_port']}`", inline=True)
        try: await interaction.response.edit_message(embed=e, view=self)
        except Exception: pass

    @discord.ui.button(label="Start", style=discord.ButtonStyle.success, emoji="▶️", row=0)
    async def btn_start(self, interaction, button):
        await interaction.response.defer()
        row = await self._get_row()
        try:
            await asyncio.to_thread(start_vps_container, row['container_id'])
            await interaction.followup.send("✅ Started", ephemeral=True)
        except Exception as ex: await interaction.followup.send(f"❌ {ex}", ephemeral=True)
        await self._refresh(interaction)

    @discord.ui.button(label="Stop", style=discord.ButtonStyle.danger, emoji="⏹️", row=0)
    async def btn_stop(self, interaction, button):
        await interaction.response.defer()
        row = await self._get_row()
        try:
            await asyncio.to_thread(stop_vps_container, row['container_id'])
            await interaction.followup.send("⏹️ Stopped", ephemeral=True)
        except Exception as ex: await interaction.followup.send(f"❌ {ex}", ephemeral=True)
        await self._refresh(interaction)

    @discord.ui.button(label="Restart", style=discord.ButtonStyle.primary, emoji="🔄", row=0)
    async def btn_restart(self, interaction, button):
        await interaction.response.defer()
        row = await self._get_row()
        try:
            await asyncio.to_thread(restart_vps_container, row['container_id'])
            await interaction.followup.send("🔄 Restarted", ephemeral=True)
        except Exception as ex: await interaction.followup.send(f"❌ {ex}", ephemeral=True)
        await self._refresh(interaction)

    @discord.ui.button(label="SSH", style=discord.ButtonStyle.secondary, emoji="🔑", row=1)
    async def btn_ssh(self, interaction, button):
        row = await self._get_row()
        await interaction.response.send_message(f"```ssh root@{get_host_ip()} -p {row['ssh_port']}```\nPassword: `||{row['root_password']}||`", ephemeral=True)

    @discord.ui.button(label="sshx", style=discord.ButtonStyle.secondary, emoji="🌐", row=1)
    async def btn_sshx(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        row = await self._get_row()
        try:
            code, out = await asyncio.to_thread(exec_in_container, row['container_id'], 'which sshx || echo MISSING')
            if 'MISSING' in out:
                await interaction.followup.send("❌ sshx missing, reinstalling...", ephemeral=True)
                await asyncio.to_thread(exec_in_container, row['container_id'], 'curl -sSf https://sshx.io/get | sh', 120)
            cmd = 'pkill -f sshx 2>/dev/null; rm -f /tmp/sshx.log; nohup sshx --name vps > /tmp/sshx.log 2>&1 & sleep 4; grep -oE "https://sshx.io/s/[A-Za-z0-9_-]+" /tmp/sshx.log | head -1'
            _, out = await asyncio.to_thread(exec_in_container, row['container_id'], cmd, 20)
            url = next((l for l in out.splitlines() if l.startswith('https://sshx.io/')), '')
            await interaction.followup.send(f"🌐 sshx: {url}" if url else "❌ Failed to get sshx URL", ephemeral=True)
        except Exception as ex: await interaction.followup.send(f"❌ {ex}", ephemeral=True)

@bot.command(name='active')
async def active_cmd(ctx, *, code=None):
    if is_activated(): return await ctx.send("✅ Already activated")
    if not is_admin_user(ctx.author.id): return await ctx.send("❌ Admin only")
    if not code: return await ctx.send("Usage: `!active <code>`")
    if code.strip() != LICENSE_CODE: return await ctx.send("❌ Invalid code")
    activate_bot()
    await ctx.send(embed=make_embed(title="🔓 Activated Successfully", color=COLOR_SUCCESS))

@bot.command(name='deploy')
@is_admin()
async def deploy_cmd(ctx, os_key, ram_mb: int, cpu: float, disk_gb: int):
    if os_key not in OS_IMAGES: return await ctx.send(f"❌ Unknown OS. Use `!os`")
    msg = await ctx.send("🔄 Deploying VPS...")
    pwd = generate_password()
    name = f"vps-{sanitize_name(ctx.author.name)}-{secrets.token_hex(3)}"
    try:
        port = await allocate_host_port()
        res = await asyncio.to_thread(create_vps_container, name, os_key, ram_mb, cpu, port, pwd, SSHX_ENABLED, CLOUDFLARE_TUNNEL_TOKEN)
    except Exception as e:
        return await msg.edit(content=f"❌ Deploy failed: `{str(e)[:400]}`")
    conn = get_db()
    cur = conn.execute('INSERT INTO vps (user_id, container_id, container_name, ram_mb, cpu, disk_gb, os_image, ssh_port, root_password, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
        (str(ctx.author.id), res['container_id'], name, ram_mb, cpu, disk_gb, os_key, port, pwd, 'running', datetime.now().isoformat()))
    vid = cur.lastrowid
    conn.commit(); conn.close()
    e = make_embed(title="✅ VPS Deployed", color=COLOR_SUCCESS)
    e.add_field(name="ID", value=f"`{vid}`")
    e.add_field(name="SSH", value=f"```ssh root@{res['host_ip']} -p {port}```", inline=False)
    e.add_field(name="Password", value=f"`||{pwd}||`", inline=False)
    await msg.edit(content=None, embed=e)

@bot.command(name='manage')
async def manage_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row: return
    status = get_vps_container_status(row['container_id'])
    e = make_embed(title=f"🛠️ Manage VPS #{vps_id}", description=f"Status: `{status}`\nOS: `{row['os_image']}`", color=COLOR_PRIMARY)
    await ctx.send(embed=e, view=ManageView(vps_id, str(row['user_id'])))

@bot.command(name='vps')
async def vps_cmd(ctx):
    conn = get_db(); rows = conn.execute('SELECT * FROM vps WHERE user_id = ? ORDER BY id DESC', (str(ctx.author.id),)).fetchall(); conn.close()
    if not rows: return await ctx.send("No VPS.")
    e = make_embed(title="Your VPS", color=COLOR_INFO)
    for r in rows:
        e.add_field(name=f"#{r['id']} {r['container_name']}", value=f"OS: `{r['os_image']}` | Port: `{r['ssh_port']}` | Status: `{get_vps_container_status(r['container_id'])}`", inline=False)
    await ctx.send(embed=e)

@bot.command(name='delete')
@is_admin()
async def delete_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row: return
    await asyncio.to_thread(delete_vps_container, row['container_id'])
    conn = get_db(); conn.execute('DELETE FROM vps WHERE id=?', (vps_id,)); conn.commit(); conn.close()
    await ctx.send(f"🗑️ Deleted VPS #{vps_id}")

@bot.command(name='ssh')
async def ssh_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row: return
    await ctx.send(f"```ssh root@{get_host_ip()} -p {row['ssh_port']}```\nPassword: `||{row['root_password']}||`")

@bot.command(name='sshx')
async def sshx_cmd(ctx, vps_id: int):
    row = await _get_vps_checked(ctx, vps_id, allow_admin=True)
    if not row: return
    _, out = await asyncio.to_thread(exec_in_container, row['container_id'], 'which sshx || echo MISSING')
    if 'MISSING' in out:
        await ctx.send("Installing sshx...")
        await asyncio.to_thread(exec_in_container, row['container_id'], 'curl -sSf https://sshx.io/get | sh', 120)
    cmd = 'pkill -f sshx 2>/dev/null; rm -f /tmp/sshx.log; nohup sshx --name vps > /tmp/sshx.log 2>&1 & sleep 4; grep -oE "https://sshx.io/s/[A-Za-z0-9_-]+" /tmp/sshx.log | head -1'
    _, out = await asyncio.to_thread(exec_in_container, row['container_id'], cmd, 20)
    url = next((l for l in out.splitlines() if l.startswith('https://sshx.io/')), '')
    await ctx.send(f"🌐 {url}" if url else "❌ sshx failed")

@bot.command(name='help')
async def help_cmd(ctx):
    p = get_setting('bot_prefix', PREFIX)
    e = make_embed(title=f"{BOT_NAME} Help", color=COLOR_PRIMARY)
    e.description = f"Prefix: `{p}`\n`!deploy <os> <ram> <cpu> <disk>`\n`!vps`\n`!manage <id>`\n`!ssh <id>`\n`!sshx <id>`\n`!delete <id>`"
    await ctx.send(embed=e)

@bot.command(name='ping')
async def ping_cmd(ctx): await ctx.send(f"🏓 {round(bot.latency*1000)}ms")

@bot.event
async def on_ready():
    logger.info(f"✅ {bot.user} is online")
    await bot.change_presence(status=discord.Status.online, activity=discord.Game(name=f"{get_setting('bot_prefix', PREFIX)}help"))

if __name__ == '__main__':
    if not DISCORD_TOKEN: logger.error("No token!"); exit(1)
    bot.run(DISCORD_TOKEN)
