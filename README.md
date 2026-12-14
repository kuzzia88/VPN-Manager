<div align="center">

# VPN Manager

**Console manager for VLESS + REALITY (Xray) VPN servers — install, remove and keep track of your VPS from one terminal on Windows, Linux or macOS.**

Add a server once, press a few keys: Xray gets installed over SSH, the client link comes back to you, and everything is stored encrypted under one master password.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D4?style=for-the-badge&logo=windows&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-supported-FCC624?style=for-the-badge&logo=linux&logoColor=black)
![macOS](https://img.shields.io/badge/macOS-supported-000000?style=for-the-badge&logo=apple&logoColor=white)
![Xray](https://img.shields.io/badge/Xray-VLESS_REALITY-1F6FEB?style=for-the-badge)
![AsyncSSH](https://img.shields.io/badge/AsyncSSH-2.x-2EA043?style=for-the-badge)
![Rich](https://img.shields.io/badge/Rich-TUI-FAE100?style=for-the-badge)
![SQLite](https://img.shields.io/badge/SQLite-aiosqlite-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Fernet](https://img.shields.io/badge/Fernet-scrypt-8B5CF6?style=for-the-badge)
![Debian](https://img.shields.io/badge/Server-Debian%20%2F%20Ubuntu-A81D33?style=for-the-badge&logo=debian&logoColor=white)

</div>

## What It Is

VPN Manager is a small terminal app for running your own VLESS + REALITY VPN on rented servers. It keeps a list of your servers, connects to them over SSH, uploads `install-vless.sh`, runs it and saves the resulting `vless://` link. You paste that link into any VLESS client (v2rayN, Happ, Incy and others) and you are connected.

Everything happens from one keyboard-driven screen built with Rich. It runs the same way on Windows, Linux and macOS. The local database is locked with a master password: server addresses, logins, passwords, SSH keys and VPN links are all encrypted.

Two install modes:

- **VPN only** — installs Xray and gives you the link.
- **All-in-one** — also generates a new SSH key, adds it to the server and turns off password login, so the server accepts only that key.

## Features

- Works on Windows, Linux and macOS from the same code base.
- Server list with live ping, SSH login type and a **VPN / no VPN** mark.
- Add, rename and delete servers. Login by password or by private key.
- One-key VLESS + REALITY install with the installer output streamed into the window.
- **All-in-one** mode: ed25519 key generation, key login check before anything is locked, password login off, warning if the server ignored the hardening.
- Uninstall that removes Xray, its config, its user and its firewall rule. Deleting a server removes its VPN too.
- **Show VPN key** for any server with an installed VPN.
- **Export SSH key to file** when you need to log in by hand.
- Encrypted storage: every field in `servers.db` is encrypted with a key derived from the master password (scrypt + Fernet).

## Quick Start

### Requirements

- Windows 10 / 11, Linux or macOS.
- Python 3.10+.
- A VPS with Debian or Ubuntu, systemd, x86_64 or arm64, and SSH access as root or a `sudo` user.

### Installation

**Windows (PowerShell)**

```powershell
git clone https://github.com/kuzzia88/VPN-Manager
cd VPN-Manager
python -m venv .venv
.venv\Scripts\activate
pip install asyncssh aiosqlite rich pyfiglet cryptography
```

**Linux / macOS**

```bash
git clone https://github.com/kuzzia88/VPN-Manager
cd VPN-Manager
python3 -m venv .venv
source .venv/bin/activate
pip install asyncssh aiosqlite rich pyfiglet cryptography
```

### Run

```powershell
# Windows
python main.py
```

```bash
# Linux / macOS
python3 main.py
```

On the first run you set the master password. It encrypts the whole database and cannot be recovered, so keep it safe.

## How To Use

1. Start the app and enter the master password.
2. **[1] My servers** → press `+` and enter the server name, IP, SSH port, user and a password or a path to a key file (for example `C:\Users\me\.ssh\id_ed25519` or `~/.ssh/id_ed25519`). The server is saved only if the SSH login works.
3. **[2] Install VPN** → pick **VPN only** or **All-in-one** → **Select from my servers** → type the server number and press `Enter`.
4. Enter a VPN name (empty = server name) and confirm with `Y`.
5. Copy the `vless://` link from the result screen into your VPN client.
6. Later, open the server from **My servers** to show the VPN key again, rename the server, export its SSH key or delete it.
7. **[3] Uninstall VPN** removes Xray from a server but keeps the server in the list.

Keys: numbers + `Enter` to pick a server, `Y` / `N` to confirm, `Esc` to go back, `0` to exit from the main menu.

## Install Modes

| Mode | What happens on the server |
| --- | --- |
| **VPN only** | Installs Xray with VLESS + REALITY, UFW, fail2ban and unattended upgrades. Password login stays on if you log in by password. |
| **All-in-one** | Same as VPN only, plus: generates an ed25519 key, adds it to `~/.ssh/authorized_keys`, checks that the key works, saves it in the database and turns password login off. Needs the `root` user. |

## Project Structure

```
VPN-Manager/
|-- main.py              # Entry point: init DB, start console
|-- install-vless.sh     # Server-side installer: Xray, REALITY, UFW, fail2ban, SSH hardening
|-- servers.db           # Encrypted local database (created on first run, git-ignored)
`-- components/
    |-- console.py       # Rich TUI: menus, server list, install / uninstall flows
    |-- ssh.py           # SSH: connect, host key pinning, install, uninstall, key generation
    |-- db.py            # SQLite storage with per-field encryption and migrations
    |-- crypto.py        # scrypt key derivation + Fernet encryption
    `-- session.py       # Master password for the current session
```

## How It Works

**Storage.** On login the master password and a stored salt go through scrypt to make one Fernet key for the session. `db.py` encrypts every server field on write and decrypts on read. Passwords, private keys and VPN links get a second layer: each is encrypted separately with its own salt. Old databases with plain-text rows are encrypted automatically on the next login.

**SSH.** `ssh.py` connects with AsyncSSH. The first successful connection saves the server's host key; every next connection must present the same key. Private keys are kept as text in the database and loaded in memory, no key file is needed.

**Keyboard.** The console reads single key presses natively on each OS, so menus, `Esc` and `Y` / `N` work the same in Windows Terminal, PowerShell, and any Linux or macOS terminal.

## Troubleshooting

**"Can't connect via SSH" when adding a server**

- Check the IP, port, user and password.
- A key file must be a private key without a passphrase.
- Four wrong passwords in 10 minutes on a server with this installer get your IP banned by fail2ban for an hour.

**"Host key is not trusted"**

- The server's SSH key changed: the server was reinstalled, or someone is in the middle. If you reinstalled it yourself, delete the server and add it again.

**Install fails with a TLS 1.3 / HTTP/2 error**

- The REALITY SNI site is not reachable from that server. The default is `www.microsoft.com`; change `REALITY_SNI` in `install-vless.sh`.

**All-in-one says password login is still ON**

- The server's `sshd_config` has no `Include /etc/ssh/sshd_config.d/*.conf`, so the hardening file is ignored. Add the include line and run the install again.

**Other services on the server stopped working after install**

- The installer resets UFW and opens only the SSH and VLESS ports. Open the other ports again with `ufw allow <port>/tcp`.

**`ssh` rejects the exported key with "UNPROTECTED PRIVATE KEY FILE" (Linux / macOS)**

- The key file is readable by other users. Fix it with `chmod 600 <key file>`.

## Stack

- [AsyncSSH](https://asyncssh.readthedocs.io/) - SSH, SFTP, key generation.
- [Rich](https://rich.readthedocs.io/) - terminal UI.
- [pyfiglet](https://github.com/pwaller/pyfiglet) - banner.
- [aiosqlite](https://github.com/omnilib/aiosqlite) - async SQLite.
- [cryptography](https://cryptography.io/) - Fernet encryption.
- [Xray-core](https://github.com/XTLS/Xray-core) - VLESS + REALITY on the server.
