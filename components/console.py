import asyncio
import codecs
import os
import select
import sys
import time
from pathlib import Path
from dotenv import load_dotenv, set_key
import os
import pyfiglet

import components.session as session

from rich.console import Console
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel

from components.crypto import Crypto as crypto
from components.db import database as db
from components.ssh import SSH


console = Console()


async def _get_escape_key(fd: int) -> str:
  await asyncio.sleep(0.025)

  if not select.select([fd], [], [], 0)[0]:
    return "\x1b"

  sequence = "\x1b"

  while len(sequence) < 8 and select.select([fd], [], [], 0)[0]:
    ch = os.read(fd, 1).decode("ascii", errors="ignore")
    sequence += ch

    if ch and (ch.isalpha() or ch == "~"):
      break

  keys = {
    "\x1b[A": "\x00H",
    "\x1bOA": "\x00H",
    "\x1b[B": "\x00P",
    "\x1bOB": "\x00P",
    "\x1b[C": "\x00M",
    "\x1bOC": "\x00M",
    "\x1b[D": "\x00K",
    "\x1bOD": "\x00K",
    "\x1b[H": "\x00G",
    "\x1bOH": "\x00G",
    "\x1b[F": "\x00O",
    "\x1bOF": "\x00O",
    "\x1b[1~": "\x00G",
    "\x1b[4~": "\x00O",
    "\x1b[2~": "\x00R",
    "\x1b[3~": "\x00S",
    "\x1b[5~": "\x00I",
    "\x1b[6~": "\x00Q",
  }

  return keys.get(sequence, "\x00")


async def get_key(poll: float = 0.01) -> str:
  if os.name == "nt":
    import msvcrt

    while not msvcrt.kbhit():
      await asyncio.sleep(poll)

    ch = msvcrt.getwch()

    if ch in ("\x00", "\xe0"):
      ch += msvcrt.getwch()

  else:
    import termios
    import tty

    if not sys.stdin.isatty():
      raise RuntimeError(
        "Keyboard input requires an interactive terminal (TTY)"
      )

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    decoder = codecs.getincrementaldecoder(
      sys.stdin.encoding or "utf-8"
    )()

    try:
      tty.setraw(fd)

      while True:
        if not select.select([fd], [], [], 0)[0]:
          await asyncio.sleep(poll)
          continue

        ch = decoder.decode(os.read(fd, 1))

        while not ch:
          if not select.select([fd], [], [], 0)[0]:
            await asyncio.sleep(poll)
            continue

          ch = decoder.decode(os.read(fd, 1))

        if ch == "\x1b":
          ch = await _get_escape_key(fd)

        elif ch == "\x7f":
          ch = "\x08"

        elif ch == "\n":
          ch = "\r"

        break

    finally:
      termios.tcsetattr(
        fd,
        termios.TCSADRAIN,
        old_settings
      )

  if ch == "\x03":
    raise KeyboardInterrupt

  return ch

class SSH_console:
  live: Live | None = None
  install_type: str | None = None

  @staticmethod
  def render(text: str, title: str | None = None, color: str = "cyan") -> Panel:
    return Panel(text, title=title, border_style=color)

  @staticmethod
  def show(text: str, title: str | None = None, color: str = "cyan") -> None:
    SSH_console.live.update(SSH_console.render(text, title, color), refresh=True)

  @staticmethod
  async def ask(body: str, title: str, hide: bool = False, footer: str = "") -> str | None:
    buf = ""
    while True:
      shown = "*" * len(buf) if hide else escape(buf)
      SSH_console.show(f"{body}\n[b]└── {shown}▌[/b]{footer}", title)
      ch = await get_key()
      if ch == "\r":
        return buf
      if ch == "\x1b":
        return None
      if ch == "\x08":
        buf = buf[:-1]
      elif ch[0] in ("\x00", "\xe0"):
        continue
      elif ch.isprintable():
        buf += ch

  @staticmethod
  async def server_ssh(server_id: int, row) -> SSH:
    name, host, port, user, auth_type, salt, token, host_key = row
    secret = crypto.decrypt_secret(session.get_master_password(), salt, token)
    auth = {"key": secret} if auth_type == "key" else {"password": secret}
    ssh = SSH(host, port, user, host_key=host_key, **auth)
    if not host_key and await ssh.check():
      await db.set_host_key(server_id, ssh.host_key)
    return ssh

  @staticmethod
  async def Start(first_time: bool = False):
    first_time = False
    if not await db.get_passphrase(): first_time = True
    console.print(pyfiglet.figlet_format("VPN  MANAGER", font="slant"), style="bold cyan")
    greeting = (
      "Welcome to the installer, let's get started!"
      if first_time
      else "You're back again, let's get started!"
    )
    error = ""

    with Live(console=console, auto_refresh=False) as live:
      SSH_console.live = live
      while True:
        body = (
          f"[b][yellow]{greeting}[/yellow][/b]\n\n"
          "[b]└─[blue][INPUT][/blue] Enter ur master password:[/b]"
        )
        if error:
          body += f"\n[red][i]{error}[/i][/red]"
        master = await SSH_console.ask(body, "Menu", hide=True)

        if first_time:
          if not master:
            error = "Password cannot be empty"
            continue
          salt, token = crypto.encrypt_secret(master, "passphrase")
          await db.add_passphrase(salt, token)
        else:
          try:
            ok = crypto.decrypt_secret(master, await db.get_salt(), await db.get_passphrase())
          except Exception:
            ok = False
          if not ok:
            error = "Invalid password"
            continue

        session.set_master_password(master)
        await db.unlock(master)
        break

      load_dotenv()
      await SSH_console.Region() if not os.getenv("REGION") else await SSH_console.Menu()
      
  @staticmethod
  async def Region(first_time : bool = True):
    regions = {
      "1": "rus",
      "2": "otr",
    }

    greeting = (
      "[b]First, select your region:[/b]\n\n"
      if first_time
      else "[b]Select your region: [/b]\n"
    )

    txt = (
      f"{greeting}\n"
      "[b]  [green][1][/green] Russia[/b]\n"
      "[b]  [green][2][/green] Other[/b]\n\n"
      "[b][red][0][/red] Exit[/b]"
    )

    while True:
      SSH_console.show(txt, "Your region")
      key = await get_key()

      if key == "0":
        return

      if key in regions:
        set_key(".env", "REGION", regions[key], quote_mode='never')
        await SSH_console.Menu()
        return regions[key]

  @staticmethod
  async def Menu():
    screens = {
      "1": SSH_console.my_servers,
      "2": SSH_console.set_installation_type,
      "3": lambda: SSH_console.my_servers(on_select=SSH_console.uninstall),
      "4": lambda: SSH_console.Region(first_time=False)
    }
    txt = (
      "[b]Menu:[/b]\n\n"
      "[b][green][1][/green] My servers[/b]\n"
      "[b][green][2][/green] Install VPN[/b]\n"
      "[b][green][3][/green] Uninstall VPN[/b]\n"
      "[b][green][4][/green] Change region[/b]\n\n"
      "[b][red][0][/red] Exit[/b]"
    )
    while True:
      SSH_console.show(txt, "Menu")
      key = await get_key()
      if key == "0":
        return
      if key in screens:
        await screens[key]()

  @staticmethod
  async def set_installation_type():
    txt = (
      "[b][violet][∗][/violet] Installation type:[/b]\n"
      "[b]  [green][1][/green] VPN only[/b]\n"
      "[b]  [green][2][/green] All-in-one[/b] [dim](VPN + new SSH key, password login off)[/dim]\n\n"
      "[dim]esc: back[/dim]"
    )
    SSH_console.show(txt, "Install")
    while (ch := await get_key()) not in ("1", "2", "\x1b"):
      pass
    if ch == "\x1b":
      return

    all_in_one = ch == "2"
    install = lambda server_id: SSH_console.installation(server_id, all_in_one)
    screens = {"1": lambda: SSH_console.my_servers(on_select=install), "2": SSH_console.add_new_server}
    txt = (
      "[b][violet][∗][/violet] Select:[/b]\n"
      "[b]  [green][1][/green] Select from my servers[/b]\n"
      "[b]  [green][2][/green] Add new[/b]\n\n"
      "[dim]esc: back[/dim]"
    )
    while True:
      SSH_console.show(txt, "Select")
      key = await get_key()
      if key == "\x1b":
        return
      if key in screens:
        await screens[key]()
  
  @staticmethod
  async def add_new_server():
    title = "New"
    esc = "\n[dim]esc: exit[/dim]"

    name = await SSH_console.ask("[b][red][Name][/red] Server name:[/b]", title, footer=esc)
    if name is None:
      return
    host = await SSH_console.ask("[b][red][IP][/red] Server IP:[/b]", title, footer=esc)
    if host is None:
      return
    port = await SSH_console.ask("[b][red][Port][/red] SSH port (empty = 22):[/b]", title, footer=esc)
    if port is None:
      return
    user = await SSH_console.ask("[b][red][User][/red] Username (empty = root):[/b]", title, footer=esc)
    if user is None:
      return
    secret = await SSH_console.ask("[b][red][Password/key][/red] Password or path to key file:[/b]", title, hide=True)
    if secret is None:
      return

    host, port, user = host.strip(), port.strip() or "22", user.strip() or "root"
    if not host or not secret or not port.isdigit():
      SSH_console.show("[b][red]IP, port or password is invalid[/red][/b]\n\n[dim]any key: back[/dim]", title, "red")
      await get_key()
      return

    auth_type = "key" if Path(secret).is_file() else "password"
    try:
      if auth_type == "key":
        secret = Path(secret).read_text(encoding="utf-8") 
      auth = {"key": secret} if auth_type == "key" else {"password": secret}
      ssh = SSH(host, port, user, timeout=5, **auth)
      ping = await ssh.check()
    except (OSError, ValueError):
      ping = False
    salt, token = crypto.encrypt_secret(session.get_master_password(), secret)

    if not ping:
      msg = "[red][-] Can't connect via SSH[/red]"
    elif not await db.add_server(name, host, port, user, auth_type, salt, token, ssh.host_key):
      msg = "[red][-] Server already exists[/red]"
    else:
      msg = f"[green][+] Server added[/green]\n[green]    SSH: {ping}ms[/green]"
    SSH_console.show(f"[b]{msg}[/b]\n\n[dim]any key: back[/dim]", title)
    await get_key()

  @staticmethod
  async def my_servers(on_select=None):
    buf, pings, last = "", [], 0.0
    footer = "number + enter: select" if on_select else "number + enter: open | +: add server"
    while True:
      rows = await db.get_servers()
      if len(pings) != len(rows) or time.monotonic() - last > 5:
        pings = await asyncio.gather(*(SSH.ping(row[2]) for row in rows))
        last = time.monotonic()

      if not rows:
        lines = "[dim]No servers[/dim]"
      else:
        lines_list = []

        for i, ((_, name, host, port, user, auth_type, vpn), latency) in enumerate(zip(rows, pings), 1):
          status = f"[green]{latency} ms[/green]" if latency is not False else "[red]OFFLINE[/red]"
          vpn = "[green]VPN[/green]" if vpn else "[dim]no VPN[/dim]"

          lines_list.append(
              f"  [b][green][{i}][/green][cyan] {escape(name)} | [/cyan]"
              f"[cyan]{escape(host)}:{port} | [/cyan]"
              f"[cyan]{escape(user)} | [/cyan]"
              f"[cyan]{escape(auth_type)} | [/cyan]"
              f"{vpn}[cyan] | [/cyan]{status}[/b]"
          )

        lines = "\n".join(lines_list)
        lines = "[b]Servers:[/b]\n" + lines

      SSH_console.show(f"{lines}\n\n[b]└── {escape(buf)}▌[/b]\n[dim]{footer} | esc: back[/dim]", "Servers")
      try:
        ch = await asyncio.wait_for(get_key(), timeout=1)
      except asyncio.TimeoutError:
        continue

      if ch == "\x1b":
        return
      if ch == "+" and not on_select:
        await SSH_console.add_new_server()
      elif ch == "\x08":
        buf = buf[:-1]
      elif ch.isdigit():
        buf += ch
      elif ch == "\r" and buf.isdigit() and 1 <= int(buf) <= len(rows):
        server_id, buf = rows[int(buf) - 1][0], ""
        if on_select:
          await on_select(server_id)
          return
        await SSH_console.server_menu(server_id)

  @staticmethod
  async def server_menu(server_id: int):
    title = "Server"
    while True:
      row = await db.get_server(server_id)
      if not row:
        return
      name, host, port, user, auth_type, *_ = row
      vpn = await db.get_vpn(server_id)

      txt = (
        f"[b][cyan]{escape(name)} | {escape(host)}:{port} | {escape(user)} | {escape(auth_type)}[/cyan][/b]\n"
        f"[b]VPN: {'[green]installed[/green]' if vpn else '[dim]not installed[/dim]'}[/b]\n\n"
        + ("[b]  [green][1][/green] Show VPN key[/b]\n" if vpn else "")
        + "[b]  [green][2][/green] Rename[/b]\n"
        "[b]  [red][3][/red] Delete[/b]\n"
        + ("[b]  [green][4][/green] Export SSH key to file[/b]\n" if auth_type == "key" else "")
        + "\n[dim]esc: back[/dim]"
      )
      SSH_console.show(txt, title)
      ch = await get_key()

      if ch == "\x1b":
        return
      if ch == "1" and vpn:
        link = crypto.decrypt_secret(session.get_master_password(), *vpn)
        SSH_console.show(f"[b]VPN key:[/b]\n\n{escape(link)}\n\n[dim]any key: back[/dim]", title, "green")
        await get_key()
      elif ch == "2":
        new_name = await SSH_console.ask(f"[b][red][Name][/red] New name for {escape(name)}:[/b]", title, footer="\n[dim]esc: back[/dim]")
        if new_name and new_name.strip():
          await db.rename_server(server_id, new_name.strip())
      elif ch == "3":
        txt = (
          f"[b][violet][∗][/violet] Delete [cyan]{escape(name)}[/cyan] ({escape(host)}) from my servers?[/b]\n"
          "[b]  [green][Y][/green] Yes[/b]\n"
          "[b]  [red][N][/red] No[/b]\n\n"
          "[d][violet][INFO][/violet] VPN will be removed from the server too[/d]\n\n"
          "[dim]esc: back[/dim]"
        )
        SSH_console.show(txt, title, "red")
        while (ch := (await get_key()).lower()) not in ("y", "n", "\x1b"):
          pass
        if ch != "y":
          continue
        SSH_console.show("[b]Removing VPN...[/b]", title, "yellow")
        try:
          await (await SSH_console.server_ssh(server_id, row)).uninstall()
        except Exception as e:
          SSH_console.show(
            f"[b][red][-] Can't remove VPN: {escape(str(e))}[/red][/b]\n\n"
            "[b]  [red][Y][/red] Delete server anyway[/b]\n\n"
            "[dim]any key: back[/dim]",
            title, "red"
          )
          if (await get_key()).lower() != "y":
            continue
        await db.delete_server(server_id)
        return
      elif ch == "4" and auth_type == "key":
        secret = crypto.decrypt_secret(session.get_master_password(), row[5], row[6])
        if "PRIVATE KEY" in secret:
          path = (Path("keys") / f"{host}_key").resolve()
          path.parent.mkdir(exist_ok=True)
          path.write_text(secret, encoding="utf-8")
          msg = f"[green][+] Saved to {escape(str(path))}[/green]\n[red]Key is NOT encrypted, delete the file after use[/red]"
        else:
          msg = f"[green]Key file: {escape(secret)}[/green]"
        SSH_console.show(f"[b]{msg}[/b]\n\n[dim]any key: back[/dim]", title)
        await get_key()

  @staticmethod
  async def installation(server_id: int, all_in_one: bool = False):
    title = "Install"
    row = await db.get_server(server_id)
    name, host, port, user, auth_type, *_ = row
    if all_in_one and user != "root":
      SSH_console.show("[b][red][-] All-in-one needs root user[/red][/b]\n\n[dim]any key: back[/dim]", title, "red")
      await get_key()
      return
    vpn_name = await SSH_console.ask(f"[b][red][Name][/red] VPN name (empty = {escape(name)}):[/b]", title, footer="\n[dim]esc: back[/dim]")
    if vpn_name is None:
      return
    vpn_name = vpn_name.strip() or name
    txt = (
      f"[b][violet][∗][/violet] Install VLESS [cyan]{escape(vpn_name)}[/cyan] on [cyan]{escape(name)}[/cyan] ({escape(host)})?[/b]\n"
      "[b]  [green][Y][/green] Yes[/b]\n"
      "[b]  [red][N][/red] No[/b]\n\n"
      + ("[d][violet][INFO][/violet] SSH login by password will be disabled, only by key[/d]\n\n" if all_in_one else "")
      + "[dim]esc: back[/dim]"
    )
    SSH_console.show(txt, title)
    while (ch := (await get_key()).lower()) not in ("y", "n", "\x1b"):
      pass
    if ch != "y":
      return

    log = []

    def on_output(line: str):
      log.append(escape(line))
      SSH_console.show("\n".join(log[-15:]), f"{title}: {escape(host)}", "yellow")

    SSH_console.show("[b]Connecting...[/b]", title, "yellow")
    try:
      ssh = await SSH_console.server_ssh(server_id, row)
      if all_in_one and auth_type == "password":
        on_output("[+] Creating SSH key")
        private, pub = SSH.make_key()
        await ssh.add_key(pub)
        # сначала проверяем вход по ключу, иначе после hardeningа останемся без доступа
        key_ssh = SSH(host, port, user, key=private, host_key=ssh.host_key)
        if not await key_ssh.check():
          raise RuntimeError("Login by new SSH key failed, password login left on")
        await db.set_auth(server_id, "key", *crypto.encrypt_secret(session.get_master_password(), private))
        ssh = key_ssh
        on_output("[+] SSH key added, server switched to key auth")
      link = await ssh.install(vpn_name, on_output)
      password_on = all_in_one and await ssh.password_login()
    except Exception as e:
      tail = "\n".join(log[-10:])
      SSH_console.show(f"{tail}\n\n[b][red][-] {escape(str(e))}[/red][/b]\n\n[dim]any key: back[/dim]", title, "red")
    else:
      await db.set_vpn(server_id, *crypto.encrypt_secret(session.get_master_password(), link))
      extra = ""
      if all_in_one:
        extra = "\n\n[green]SSH key saved (encrypted), export: My servers → server → [4][/green]"
        if password_on:
          extra += "\n[red][!] Password login is still ON: sshd_config has no Include for sshd_config.d[/red]"
      SSH_console.show(f"[b][green][+] VLESS installed[/green][/b]\n\n{escape(link)}[b]{extra}[/b]\n\n[dim]any key: back[/dim]", title, "green")
    await get_key()

  @staticmethod
  async def uninstall(server_id: int):
    title = "Uninstall"
    row = await db.get_server(server_id)
    name, host, *_ = row
    txt = (
      f"[b][violet][∗][/violet] Remove VLESS from [cyan]{escape(name)}[/cyan] ({escape(host)})?[/b]\n"
      "[b]  [green][Y][/green] Yes[/b]\n"
      "[b]  [red][N][/red] No[/b]\n\n"
      "[d][violet][INFO][/violet] All VPN clients of this server will stop working[/d]\n\n"
      "[dim]esc: back[/dim]"
    )
    SSH_console.show(txt, title)
    while (ch := (await get_key()).lower()) not in ("y", "n", "\x1b"):
      pass
    if ch != "y":
      return

    SSH_console.show("[b]Removing...[/b]", title, "yellow")
    try:
      out = await (await SSH_console.server_ssh(server_id, row)).uninstall()
    except Exception as e:
      SSH_console.show(f"[b][red][-] {escape(str(e))}[/red][/b]\n\n[dim]any key: back[/dim]", title, "red")
    else:
      await db.set_vpn(server_id, None, None)
      SSH_console.show(f"[b][green]{escape(out)}[/green][/b]\n\n[dim]any key: back[/dim]", title, "green")
    await get_key()