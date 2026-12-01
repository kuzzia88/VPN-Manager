#!/usr/bin/env bash
# =============================================================================
#  Xray: VLESS + XTLS-Vision + REALITY  — защищённая установка на VPS
#  ОС: Debian 11/12/13, Ubuntu 22.04/24.04 (x86_64 / arm64)
#
#  Необязательные переменные окружения:
#    REALITY_SNI=www.microsoft.com  сайт для маскировки (нужны TLS 1.3 + HTTP/2)
#    VLESS_PORT=443                 порт VLESS
#    XRAY_VERSION=v25.x.x           закрепить версию Xray (по умолчанию последняя)
#    SERVER_ADDR=1.2.3.4            адрес сервера в ссылке (по умолчанию определяется)
#    LINK_NAME=My-VPN               название подключения в клиенте (URL-кодированное)
#                                   HARDEN_SSH=0 — оставить/вернуть вход по паролю
#    ENABLE_FIREWALL=1              настроить UFW (открыты только SSH и VLESS)
#    ENABLE_FAIL2BAN=1              защита SSH от перебора
#  Пример:  sudo REALITY_SNI=dl.google.com bash install-vless.sh
# =============================================================================
set -Eeuo pipefail
umask 077

REALITY_SNI="${REALITY_SNI:-www.microsoft.com}"
VLESS_PORT="${VLESS_PORT:-443}"
XRAY_VERSION="${XRAY_VERSION:-}"
SERVER_ADDR="${SERVER_ADDR:-}"
LINK_NAME="${LINK_NAME:-VLESS-REALITY}"
HARDEN_SSH="${HARDEN_SSH:-1}"
ENABLE_FIREWALL="${ENABLE_FIREWALL:-1}"
ENABLE_FAIL2BAN="${ENABLE_FAIL2BAN:-1}"

XRAY_BIN=/usr/local/bin/xray
XRAY_ASSETS=/usr/local/share/xray
XRAY_ETC=/usr/local/etc/xray
XRAY_CONF="$XRAY_ETC/config.json"
CLIENT_FILE="$XRAY_ETC/client-link.txt"
UNIT=/etc/systemd/system/xray.service

c_ok=$'\e[32m'; c_warn=$'\e[33m'; c_err=$'\e[31m'; c_off=$'\e[0m'
log()  { printf '%s[+]%s %s\n' "$c_ok" "$c_off" "$*"; }
warn() { printf '%s[!]%s %s\n' "$c_warn" "$c_off" "$*" >&2; }
die()  { printf '%s[x]%s %s\n' "$c_err" "$c_off" "$*" >&2; exit 1; }
trap 'die "Ошибка в строке $LINENO: $BASH_COMMAND"' ERR

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# ---------------------------------------------------------------- проверки ---
[[ $EUID -eq 0 ]] || die "Запустите от root: sudo bash $0"
. /etc/os-release
[[ "${ID:-}" == "debian" || "${ID:-}" == "ubuntu" || "${ID_LIKE:-}" == *debian* ]] \
  || die "Поддерживаются только Debian/Ubuntu (обнаружено: ${PRETTY_NAME:-unknown})"
command -v systemctl >/dev/null || die "Нужен systemd"

case "$(uname -m)" in
  x86_64|amd64)  XRAY_ARCH=64 ;;
  aarch64|arm64) XRAY_ARCH=arm64-v8a ;;
  *) die "Неподдерживаемая архитектура: $(uname -m)" ;;
esac

[[ "$VLESS_PORT" =~ ^[0-9]+$ ]] && (( VLESS_PORT >= 1 && VLESS_PORT <= 65535 )) \
  || die "Некорректный VLESS_PORT: $VLESS_PORT"
[[ "$REALITY_SNI" =~ ^[A-Za-z0-9.-]+$ ]] || die "Некорректный REALITY_SNI: $REALITY_SNI"
[[ "$LINK_NAME" =~ ^[A-Za-z0-9%._~-]+$ ]] || die "LINK_NAME должен быть URL-кодирован (пробел = %20)"

# ------------------------------------------------------------- пакеты/ОС ---
log "Обновляю систему и ставлю зависимости…"
export DEBIAN_FRONTEND=noninteractive
APT_OPTS=(-y -q -o Acquire::Retries=3 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

apt_retry() {
  local i extra=()
  for i in 1 2 3 4; do
    apt-get "${APT_OPTS[@]}" "${extra[@]}" "$@" && return 0
    warn "apt-get $1: попытка $i/4 не удалась, повтор через $((i * 15)) с…"
    sleep $((i * 15))
    extra=(-o Acquire::ForceIPv4=true)
    apt-get -q "${extra[@]}" update || true
  done
  return 1
}

apt_retry update || die "apt-get update не работает — проверьте сеть/зеркала"
apt_retry upgrade \
  || warn "Обновление системы не завершено (зеркало недоступно). Продолжаю; unattended-upgrades доставит пакеты позже."
apt_retry install \
  curl ca-certificates unzip jq openssl qrencode iproute2 \
  unattended-upgrades apt-listchanges ufw fail2ban python3-systemd \
  || die "Не удалось установить зависимости — зеркало Ubuntu недоступно, повторите позже"

log "Включаю автоматические обновления безопасности…"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
EOF
systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true

log "Включаю синхронизацию времени (NTP)…"
timedatectl set-ntp true 2>/dev/null || warn "Не удалось включить NTP — проверьте время вручную"

# ------------------------------------------------------- проверка SNI ---
log "Проверяю, что $REALITY_SNI поддерживает TLS 1.3 + HTTP/2…"
if ! timeout 15 openssl s_client -connect "$REALITY_SNI:443" -servername "$REALITY_SNI" \
      -tls1_3 -alpn h2 </dev/null 2>/dev/null | grep -q 'ALPN protocol: h2'; then
  die "$REALITY_SNI не отдаёт TLS 1.3 + h2 с этого сервера. Укажите другой: REALITY_SNI=dl.google.com"
fi

# ------------------------------------------------- установка Xray-core ---
if [[ -z "$XRAY_VERSION" ]]; then
  XRAY_VERSION="$(curl -fsSL --proto '=https' --tlsv1.2 \
    https://api.github.com/repos/XTLS/Xray-core/releases/latest | jq -r '.tag_name')"
fi
[[ "$XRAY_VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Не удалось определить версию Xray ($XRAY_VERSION)"

log "Скачиваю Xray $XRAY_VERSION (официальный релиз GitHub XTLS/Xray-core)…"
BASE="https://github.com/XTLS/Xray-core/releases/download/${XRAY_VERSION}"
ZIP="Xray-linux-${XRAY_ARCH}.zip"
curl -fsSL --proto '=https' --tlsv1.2 -o "$TMP/$ZIP"      "$BASE/$ZIP"
curl -fsSL --proto '=https' --tlsv1.2 -o "$TMP/$ZIP.dgst" "$BASE/$ZIP.dgst"

EXPECTED="$(awk -F'= *' '/^SHA2-256=/{print $2; exit}' "$TMP/$ZIP.dgst" | tr -d '[:space:]')"
ACTUAL="$(sha256sum "$TMP/$ZIP" | awk '{print $1}')"
[[ -n "$EXPECTED" && "$EXPECTED" == "$ACTUAL" ]] || die "SHA-256 не совпадает! Ожидалось $EXPECTED, получено $ACTUAL"
log "Контрольная сумма SHA-256 совпадает"

mkdir -p "$TMP/x"
unzip -q -o "$TMP/$ZIP" xray geoip.dat geosite.dat -d "$TMP/x"
install -m 0755 -o root -g root "$TMP/x/xray" "$XRAY_BIN"
install -d -m 0755 -o root -g root "$XRAY_ASSETS"
install -m 0644 -o root -g root "$TMP/x/geoip.dat" "$TMP/x/geosite.dat" "$XRAY_ASSETS/"
export XRAY_LOCATION_ASSET="$XRAY_ASSETS"

if ! id xray &>/dev/null; then
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin xray
fi

# --------------------------------------------------- ключи и конфигурация ---
install -d -m 0750 -o root -g xray "$XRAY_ETC"

if [[ -s "$XRAY_CONF" ]]; then
  log "Найден существующий конфиг — сохраняю UUID и ключи"
  UUID="$(jq -r '.inbounds[0].settings.clients[0].id'                "$XRAY_CONF")"
  PRIV="$(jq -r '.inbounds[0].streamSettings.realitySettings.privateKey' "$XRAY_CONF")"
  SID="$(jq -r '.inbounds[0].streamSettings.realitySettings.shortIds[0]' "$XRAY_CONF")"
  REALITY_SNI="$(jq -r '.inbounds[0].streamSettings.realitySettings.serverNames[0]' "$XRAY_CONF")"
  VLESS_PORT="$(jq -r '.inbounds[0].port' "$XRAY_CONF")"
  cp -a "$XRAY_CONF" "$XRAY_CONF.bak.$(date +%s)"
else
  log "Генерирую UUID, ключи x25519 и shortId…"
  UUID="$("$XRAY_BIN" uuid)"
  PRIV="$("$XRAY_BIN" x25519 | awk -F': *' 'tolower($1) ~ /private/ {print $2; exit}')"
  SID="$(openssl rand -hex 8)"
fi

# Публичный ключ выводим из приватного
KEYS="$("$XRAY_BIN" x25519 -i "$PRIV")"
PUB="$(awk -F': *' 'tolower($1) ~ /public|password/ {print $2; exit}' <<<"$KEYS")"
[[ -n "$UUID" && -n "$PRIV" && -n "$PUB" && -n "$SID" ]] || die "Не удалось получить ключи"

jq -n \
  --arg uuid "$UUID" --arg priv "$PRIV" --arg sid "$SID" \
  --arg sni "$REALITY_SNI" --argjson port "$VLESS_PORT" '
{
  log: { loglevel: "warning", access: "none", dnsLog: false },
  dns: { servers: ["https+local://1.1.1.1/dns-query", "https+local://8.8.8.8/dns-query"],
         queryStrategy: "UseIP" },
  inbounds: [{
    tag: "vless-reality",
    port: $port,
    protocol: "vless",
    settings: {
      clients: [{ id: $uuid, flow: "xtls-rprx-vision", email: "main@vless" }],
      decryption: "none"
    },
    streamSettings: {
      network: "tcp",
      security: "reality",
      realitySettings: {
        show: false,
        dest: ($sni + ":443"),
        xver: 0,
        serverNames: [$sni],
        privateKey: $priv,
        shortIds: [$sid]
      }
    },
    sniffing: { enabled: true, destOverride: ["http", "tls", "quic"], routeOnly: true }
  }],
  outbounds: [
    { tag: "direct", protocol: "freedom" },
    { tag: "block",  protocol: "blackhole" }
  ],
  routing: {
    domainStrategy: "IPIfNonMatch",
    rules: [
      { type: "field", ip: ["geoip:private"], outboundTag: "block" },
      { type: "field", protocol: ["bittorrent"], outboundTag: "block" },
      { type: "field", port: "25,465,587", outboundTag: "block" }
    ]
  },
  policy: { levels: { "0": { handshake: 4, connIdle: 300 } } }
}' > "$TMP/config.json"

"$XRAY_BIN" run -test -config "$TMP/config.json" >/dev/null || die "Xray отклонил конфигурацию"
install -m 0640 -o root -g xray "$TMP/config.json" "$XRAY_CONF"

# ----------------------------------------------------- systemd + sandbox ---
log "Создаю изолированный systemd-сервис…"
cat > "$UNIT" <<EOF
[Unit]
Description=Xray (VLESS REALITY)
Documentation=https://github.com/XTLS/Xray-core
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=xray
Group=xray
Environment=XRAY_LOCATION_ASSET=$XRAY_ASSETS
ExecStart=$XRAY_BIN run -config $XRAY_CONF
Restart=on-failure
RestartSec=3
RestartPreventExitStatus=23
LimitNOFILE=1048576

# --- только право слушать порты < 1024, больше ничего ---
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_BIND_SERVICE
NoNewPrivileges=true

# --- изоляция файловой системы и ядра ---
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
DevicePolicy=closed
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectKernelLogs=true
ProtectControlGroups=true
ProtectClock=true
ProtectHostname=true
ProtectProc=invisible
ProcSubset=pid
UMask=0077

# --- ограничение системных вызовов ---
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictNamespaces=true
RestrictRealtime=true
RestrictSUIDSGID=true
LockPersonality=true
MemoryDenyWriteExecute=true
RemoveIPC=true
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM

[Install]
WantedBy=multi-user.target
EOF

# ---------------------------------------------------- сеть / sysctl ---
log "Включаю BBR и сетевой hardening ядра…"
cat > /etc/sysctl.d/99-vless-hardening.conf <<'EOF'
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.ipv4.tcp_fastopen = 3
net.ipv4.tcp_syncookies = 1
net.ipv4.tcp_rfc1337 = 1
net.ipv4.conf.all.rp_filter = 1
net.ipv4.conf.default.rp_filter = 1
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.default.accept_redirects = 0
net.ipv4.conf.all.send_redirects = 0
net.ipv4.conf.all.accept_source_route = 0
net.ipv6.conf.all.accept_redirects = 0
net.ipv6.conf.default.accept_redirects = 0
net.ipv6.conf.all.accept_source_route = 0
net.ipv4.icmp_echo_ignore_broadcasts = 1
net.ipv4.icmp_ignore_bogus_error_responses = 1
kernel.kptr_restrict = 2
kernel.dmesg_restrict = 1
kernel.unprivileged_bpf_disabled = 1
net.core.bpf_jit_harden = 2
fs.protected_symlinks = 1
fs.protected_hardlinks = 1
EOF
sysctl --system >/dev/null 2>&1 || warn "Часть параметров sysctl не применилась (бывает на OpenVZ/LXC)"

# ---------------------------------------------------------------- SSH ---
mkdir -p /run/sshd 
SSH_PORTS="$(sshd -T 2>/dev/null | awk '$1=="port"{print $2}' | sort -u || true)"
[[ -n "$SSH_PORTS" ]] || SSH_PORTS=22

if [[ "$HARDEN_SSH" == "1" ]]; then
  HAS_KEYS=0
  for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do
    [[ -s "$f" ]] && grep -qE '^(ssh-|ecdsa-|sk-)' "$f" && HAS_KEYS=1
  done
  if [[ $HAS_KEYS -eq 1 ]] && grep -qiE '^\s*Include\s+/etc/ssh/sshd_config\.d/' /etc/ssh/sshd_config; then
    log "Ужесточаю SSH (вход только по ключу)…"
    cat > /etc/ssh/sshd_config.d/00-hardening.conf <<'EOF'
PermitRootLogin prohibit-password
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
PubkeyAuthentication yes
MaxAuthTries 3
LoginGraceTime 30
X11Forwarding no
AllowAgentForwarding no
ClientAliveInterval 300
ClientAliveCountMax 2
EOF
    if sshd -t; then
      systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
    else
      rm -f /etc/ssh/sshd_config.d/00-hardening.conf
      warn "sshd отклонил настройки — откатил, SSH не тронут"
    fi
  else
    warn "SSH-ключи не найдены — вход по паролю НЕ отключён. Добавьте ключ и перезапустите скрипт."
  fi
elif [[ -f /etc/ssh/sshd_config.d/00-hardening.conf ]]; then
  log "Возвращаю вход по паролю в SSH…"
  rm -f /etc/ssh/sshd_config.d/00-hardening.conf
  sshd -t && { systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true; }
fi

# ---------------------------------------------------------- fail2ban ---
if [[ "$ENABLE_FAIL2BAN" == "1" ]]; then
  log "Настраиваю fail2ban для SSH…"
  cat > /etc/fail2ban/jail.d/sshd-local.conf <<EOF
[sshd]
enabled  = true
backend  = systemd
port     = $(tr '\n' ',' <<<"$SSH_PORTS" | sed 's/,$//')
maxretry = 4
findtime = 10m
bantime  = 1h
bantime.increment = true
EOF
  systemctl enable fail2ban >/dev/null 2>&1 || true
  systemctl restart fail2ban || warn "fail2ban не запустился — проверьте: journalctl -u fail2ban"
fi

# ---------------------------------------------------------- firewall ---
if [[ "$ENABLE_FIREWALL" == "1" ]]; then
  log "Настраиваю UFW: открыт только SSH ($SSH_PORTS) и VLESS ($VLESS_PORT)…"
  ufw --force reset >/dev/null
  ufw default deny incoming  >/dev/null
  ufw default allow outgoing >/dev/null
  for p in $SSH_PORTS; do ufw limit "$p/tcp" comment 'SSH' >/dev/null; done
  ufw allow "$VLESS_PORT/tcp" comment 'VLESS REALITY' >/dev/null
  ufw --force enable >/dev/null
fi

# ------------------------------------------------------------ запуск ---
if ss -ltnH "sport = :$VLESS_PORT" | grep -qv xray && ! systemctl is-active -q xray; then
  die "Порт $VLESS_PORT уже занят другим процессом: $(ss -ltnpH "sport = :$VLESS_PORT")"
fi
systemctl daemon-reload
systemctl enable xray >/dev/null 2>&1
systemctl restart xray
sleep 2
systemctl is-active -q xray || { journalctl -u xray -n 30 --no-pager; die "Xray не запустился"; }

# ------------------------------------------------------- ссылка клиента ---
if [[ -z "$SERVER_ADDR" ]]; then
  SERVER_ADDR="$(curl -4 -fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)"
  [[ -n "$SERVER_ADDR" ]] || SERVER_ADDR="$(ip -4 route get 1.1.1.1 | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
fi
HOST="$SERVER_ADDR"; [[ "$HOST" == *:* ]] && HOST="[$HOST]"

LINK="vless://${UUID}@${HOST}:${VLESS_PORT}?encryption=none&flow=xtls-rprx-vision&security=reality&sni=${REALITY_SNI}&fp=chrome&pbk=${PUB}&sid=${SID}&type=tcp&headerType=none#${LINK_NAME}"
printf '%s\n' "$LINK" > "$CLIENT_FILE"
chmod 600 "$CLIENT_FILE"

echo
log "Готово! Xray $XRAY_VERSION работает."
echo "------------------------------------------------------------------"
echo " Адрес:       $SERVER_ADDR"
echo " Порт:        $VLESS_PORT"
echo " UUID:        $UUID"
echo " Flow:        xtls-rprx-vision"
echo " Security:    reality"
echo " SNI:         $REALITY_SNI"
echo " Fingerprint: chrome"
echo " PublicKey:   $PUB"
echo " ShortId:     $SID"
echo "------------------------------------------------------------------"
echo " Ссылка для импорта (сохранена в $CLIENT_FILE):"
echo
echo "$LINK"
echo
qrencode -t ansiutf8 "$LINK" || true
echo
