import asyncio
import platform
import re
import shlex
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import asyncssh

SCRIPT = Path(__file__).resolve().parent.parent / "install-vless.sh"
REMOTE_LINK = "/usr/local/etc/xray/client-link.txt"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
UNINSTALL = """
PORT=$(jq -r '.inbounds[0].port' /usr/local/etc/xray/config.json 2>/dev/null || true)
systemctl disable --now xray 2>/dev/null || true
rm -f /etc/systemd/system/xray.service /usr/local/bin/xray
rm -rf /usr/local/etc/xray /usr/local/share/xray
systemctl daemon-reload
id xray >/dev/null 2>&1 && userdel xray
if [ -n "$PORT" ] && command -v ufw >/dev/null; then ufw delete allow "$PORT/tcp" || true; fi
echo "[+] Xray removed"
"""


class SSH:
  def __init__(self, host: str, port: int = 22, user: str = "root", password: str | None = None, key: str | None = None, host_key: str | None = None, timeout: int = 20):
    self.host = host
    self.port = int(port)
    self.user = user
    self.password = password
    self.key = key  # текст приватного ключа (или путь к файлу у старых серверов)
    self.host_key = host_key 
    self.timeout = timeout

  async def check(self) -> int | bool:
    """Пробует подключиться, возвращает задержку в мс или False."""
    start = time.perf_counter()
    try:
      async with await self.connect():
        return int((time.perf_counter() - start) * 1000)
    except (OSError, asyncssh.Error, TimeoutError):
      return False

  @staticmethod
  async def ping(host: str) -> int | bool:
    win = platform.system() == "Windows"
    args = ["ping", "-n", "1", "-w", "2000", host] if win else ["ping", "-c", "1", "-W", "2", host]
    try:
      proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
      out, _ = await asyncio.wait_for(proc.communicate(), timeout=3)
      out = out.decode("cp866" if win else "utf-8", errors="replace")
      m = re.search(r"(?:time|время)[=<]\s*(\d+(?:[.,]\d+)?)\s*(?:ms|мс)", out, re.IGNORECASE)
      return int(float(m.group(1).replace(",", "."))) if m else False
    except (OSError, asyncio.TimeoutError):
      return False

  @staticmethod
  def make_key() -> tuple[str, str]:
    """Генерит ed25519, возвращает (приватный, публичный) текстом"""
    key = asyncssh.generate_private_key("ssh-ed25519", comment="vpn-manager")
    return key.export_private_key().decode(), key.export_public_key().decode().strip()

  async def password_login(self) -> bool:
    """Включён ли ещё вход по паролю (нужен root)"""
    async with await self.connect() as conn:
      res = await conn.run("sshd -T 2>/dev/null | grep -i '^passwordauthentication'", check=False)
    return "yes" in res.stdout.lower()

  async def add_key(self, pub: str) -> None:
    cmd = f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo {shlex.quote(pub)} >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
    async with await self.connect() as conn:
      res = await conn.run(cmd, check=False)
    if res.exit_status != 0:
      raise RuntimeError(res.stderr.strip() or "Can't add SSH key")

  async def connect(self) -> asyncssh.SSHClientConnection:
    keys = None
    if self.key:
      keys = [asyncssh.import_private_key(self.key)] if "PRIVATE KEY" in self.key else [self.key]
    conn = await asyncssh.connect(
      self.host, port=self.port, username=self.user, password=self.password, client_keys=keys,
      known_hosts=([asyncssh.import_public_key(self.host_key)], [], []) if self.host_key else None,
      connect_timeout=self.timeout, login_timeout=self.timeout,
    )
    if not self.host_key:
      self.host_key = conn.get_server_host_key().export_public_key().decode().strip()
    return conn

  async def install(self, name: str = "VLESS", on_output=None) -> str:
    """Заливает install-vless.sh, возвращает vless://"""
    remote = f"/tmp/install-vless-{uuid.uuid4().hex}.sh"
    env = {
      "LINK_NAME": quote(name.strip() or "VLESS", safe=""),
      "HARDEN_SSH": "0" if self.password else "1",
    }
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    sudo = "" if self.user == "root" else "sudo -S -p '' "
    pw = (self.password or "") + "\n"  # sudo -S читает пароль из stdin

    async with await self.connect() as conn:
      try:
        async with conn.start_sftp_client() as sftp:
          await sftp.put(str(SCRIPT), remote)

        proc = await conn.create_process(f"{sudo}env {env} bash {remote}", stderr=asyncssh.STDOUT, encoding="utf-8", errors="replace")
        if sudo:
          proc.stdin.write(pw)
        proc.stdin.write_eof()
        async for line in proc.stdout:
          if on_output:
            on_output(ANSI.sub("", line.rstrip()))
        res = await proc.wait()
        if res.exit_status != 0:
          raise RuntimeError(f"install-vless.sh exited with code {res.exit_status}")

        res = await conn.run(f"{sudo}cat {REMOTE_LINK}", input=pw if sudo else None, check=False)
        link = next((l.strip() for l in res.stdout.splitlines() if l.strip().startswith("vless://")), None)
        if not link:
          raise RuntimeError(res.stderr.strip() or "vless:// link not found")
        return link
      finally:
        try:
          await conn.run(f"rm -f {remote}", check=False, timeout=5)
        except (OSError, asyncssh.Error, TimeoutError):
          pass

  async def uninstall(self) -> str:
    sudo = "" if self.user == "root" else "sudo -S -p '' "
    async with await self.connect() as conn:
      res = await conn.run(f"{sudo}bash -c {shlex.quote(UNINSTALL)}", input=(self.password or "") + "\n" if sudo else None, check=False, timeout=60)
    out = ANSI.sub("", res.stdout + res.stderr).strip()
    if res.exit_status != 0:
      raise RuntimeError(out or f"uninstall exited with code {res.exit_status}")
    return out
