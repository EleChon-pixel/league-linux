#!/usr/bin/env bash
# Record what the Riot Client and League send, through mitmproxy, once.
#
#   scripts/telemetry-audit.sh [seconds]     (default: until Ctrl+C)
#
# Transparent mode (default when the runtime supports darling-lol's RCLOL_NETNS_HOOK):
# the session runs in its own network namespace (scripts/audit-netns.sh) whose TCP and
# DNS all go through a WireGuard tunnel into mitmproxy, so clients that ignore proxy
# settings (Riot's login, entitlements, platform and chat services) are recorded too.
# UDP other than DNS (game traffic) is not tunnelled. Proxy mode (LEAGUE_AUDIT_MODE=proxy,
# or older runtimes) only sees clients that honour http(s)_proxy.
#
# A dedicated mitmproxy CA (kept in $LEAGUE_LINUX_HOME/audit/mitmproxy, mode 0700) is
# trusted in the guest for the duration of the run (System keychain plus admin trust
# settings, as `security add-trusted-cert -d` does on a Mac) and removed again afterwards.
# Requests are written, with credentials, tokens and account names redacted, to
# $LEAGUE_LINUX_HOME/audit/telemetry-<time>.jsonl (mode 0600). Hosts that refuse the CA
# are listed as pinned and then passed through untouched, so they keep working.
# In transparent mode the session also runs with SSLKEYLOGFILE set and its TCP is captured:
# the League client and the game refuse the CA, but their libcurl logs each connection's
# TLS keys, so scripts/telemetry-audit-decrypt.py reads their requests afterwards (to
# telemetry-<time>.keylog.jsonl, same redaction). The capture and the keys are deleted
# after that unless LEAGUE_AUDIT_KEEP_CAPTURE=1. Vanguard's own TLS library ignores the
# variable and encrypts its payloads itself, so those stay unread.
# Connections that did not go through mitmproxy (sampled from the session's sockets every
# 2 s; UDP only when connected) go to telemetry-<time>.connections.tsv.
set -euo pipefail
umask 077

home=${LEAGUE_LINUX_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/league-linux}
here=$(CDPATH="" cd -- "$(dirname -- "$0")" && pwd)
launcher=${LEAGUE_LINUX_BIN:-$HOME/.local/bin/league-linux}
mitmdump=${MITMDUMP:-$(command -v mitmdump || echo "$HOME/.local/bin/mitmdump")}
port=${LEAGUE_AUDIT_PORT:-18080}
wg_port=${LEAGUE_AUDIT_WG_PORT:-51820}
duration=${1:-}
[[ -z "$duration" || "$duration" =~ ^[1-9][0-9]{0,7}$ ]] || { echo "Expected positive seconds" >&2; exit 2; }
audit="$home/audit"
confdir="$audit/mitmproxy"
log="$audit/telemetry-$(date +%Y%m%d-%H%M%S)-$$.jsonl"
connections="${log%.jsonl}.connections.tsv"
pcap="${log%.jsonl}.pcap"
keys="${log%.jsonl}.tls-keys.log"
decrypted="${log%.jsonl}.keylog.jsonl"
guest_keys=/Users/Shared/.league-audit-tls-keys.log
host_keys="$home/prefix$guest_keys"
pasta_pid="$audit/.pasta.pid"
netns_pid="$audit/.netns.pid"
active="$audit/.active"
unit=league-linux-session.service
guest_ca=/Users/Shared/.league-audit-ca.pem
host_ca="$home/prefix$guest_ca"
proxy="http://127.0.0.1:$port"
proxy_vars="http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy NO_PROXY RCLOL_KEEP_HOST_ENV"


[ -x "$mitmdump" ] || { echo "mitmdump not found; install mitmproxy (uv tool install --python 3.12 mitmproxy)" >&2; exit 1; }
mkdir -p "$home"
exec 9>"$home/audit.lock"
flock -n 9 || { echo "Another audit, cleanup or launch is active." >&2; exit 1; }
[ ! -L "$audit" ] || { echo "Refusing a linked audit directory" >&2; exit 1; }
mkdir -p "$confdir"
chmod 700 "$audit" "$confdir"

budget=${LEAGUE_AUDIT_MAX_MIB:-512}
[[ "$budget" =~ ^[1-9][0-9]{0,6}$ ]] || { echo "Expected a positive MiB budget" >&2; exit 2; }
check_budget() {
  local usage
  usage=$(du -sb -- "$audit") || return 1
  if (( ${usage%%[[:space:]]*} >= budget * 1024 * 1024 )); then
    echo "Audit storage budget reached. Review league-linux audit-clean before retrying." >&2
    return 1
  fi
}
check_budget

mode=${LEAGUE_AUDIT_MODE:-}
if [ -z "$mode" ]; then
  if grep -q RCLOL_NETNS_HOOK "$home/package/bin/.darling-lol-wrapped" 2>/dev/null; then
    mode=transparent
  else
    mode=proxy
    echo "This runtime has no RCLOL_NETNS_HOOK (run league-linux prepare); proxy mode only." >&2
  fi
fi
case "$mode" in
  transparent)
    nix=$(command -v nix || echo "$HOME/.nix-profile/bin/nix")
    nix_build() { "$nix" --extra-experimental-features 'nix-command flakes' build --no-link --print-out-paths "$1"; }
    PASTA=${PASTA:-$(nix_build nixpkgs#passt | grep -v -- '-man$' | head -1)/bin/pasta}
    WG=${WG:-$(nix_build nixpkgs#wireguard-tools | grep -v -- '-man$' | head -1)/bin/wg}
    [ -x "$PASTA" ] && [ -x "$WG" ] || { echo "pasta or wg missing ($PASTA, $WG)" >&2; exit 1; }
    TSHARK=${TSHARK:-$(command -v tshark || echo "$(nix_build nixpkgs#wireshark-cli | head -1)/bin/tshark")}
    [ -x "$TSHARK" ] || { echo "tshark missing ($TSHARK)" >&2; exit 1; }
    export TSHARK
    for tool in nsenter ip nft tcpdump; do
      command -v "$tool" >/dev/null || { echo "$tool is required for transparent mode" >&2; exit 1; }
    done
    mitm_mode=(--mode "wireguard@127.0.0.1:$wg_port");;
  proxy) mitm_mode=(--listen-host 127.0.0.1 --listen-port "$port");;
  *) echo "LEAGUE_AUDIT_MODE must be transparent or proxy" >&2; exit 2;;
esac

guest() { # run one command in the guest through the launcher's backend environment
  LEAGUE_LINUX_ROOT="$here/.." python3 - "$@" <<'EOF'
import os, subprocess, sys
sys.path.insert(0, os.environ["LEAGUE_LINUX_ROOT"])
import league_linux as L
m = L.Manager()
env = m.environment()
backend = m.backend()
env["DARLING_PACKAGE_ID"] = str(backend.resolve().parent.parent / "share/darling-lol")
command = " ".join("'" + a.replace("'", "'\\''") + "'" for a in sys.argv[1:])
script = ("PATH=$DARLING_RUNNER_DIR:$PATH darling shell " + command +
          "; status=$?; PATH=$DARLING_RUNNER_DIR:$PATH darling shutdown >/dev/null 2>&1; exit $status")
sys.exit(subprocess.run([str(backend), "--shell", "-c", script], env=env, cwd=str(m.workspace)).returncode)
EOF
}

# First start creates the CA (and the WireGuard keys) in confdir.
if [ ! -f "$confdir/mitmproxy-ca-cert.pem" ] || { [ "$mode" = transparent ] && [ ! -f "$confdir/wireguard.conf" ]; }; then
  timeout 5 "$mitmdump" --set confdir="$confdir" "${mitm_mode[@]}" >/dev/null 2>&1 || true
fi
[ -f "$confdir/mitmproxy-ca-cert.pem" ] || { echo "mitmproxy did not create its CA in $confdir" >&2; exit 1; }

# Connections of the session that did not go through mitmproxy: in proxy mode every
# outside connection of its processes; in transparent mode the UDP that leaves the
# namespace untunnelled (not DNS, not the tunnel itself).
watch_connections() {
  local awk_filter='
    $6 ~ /^(127\.|\[::1\]|\[::ffff:127\.|\*|0\.0\.0\.0:|\[::\]:)/ { next }
    mode == "transparent" && ($1 != "udp" || $6 ~ /^10\.0\.0\.53:/ || $6 ~ (":" wg "$")) { next }
    {
      n = split($0, part, "pid=")
      for (i = 2; i <= n; i++) {
        split(part[i], f, ",")
        if (mode == "transparent" || index(pids, " " f[1] " ")) {
          name = $0; sub(/.*users:\(\("/, "", name); sub(/".*/, "", name)
          print $1 "\t" $6 "\t" name
          break
        }
      }
    }'
  while sleep 2; do
    if [ "$mode" = transparent ]; then
      [ -s "$netns_pid" ] || continue
      nsenter --target "$(cat "$netns_pid")" --user --net ss -tunpH 2>/dev/null |
        awk -v mode="$mode" -v wg="$wg_port" -v pids="" "$awk_filter"
    else
      cg=$(systemctl --user show -p ControlGroup --value "$unit" 2>/dev/null) || continue
      [ -n "$cg" ] && [ -d "/sys/fs/cgroup$cg" ] || continue
      pids=$(find "/sys/fs/cgroup$cg" -name cgroup.procs -exec cat {} + 2>/dev/null | tr '\n' ' ')
      ss -tunpH 2>/dev/null | awk -v mode="$mode" -v wg="$wg_port" -v pids=" $pids " "$awk_filter"
    fi
  done >> "$connections"
}

cleanup() {
  local status=$? failed=0
  trap - EXIT
  trap '' INT TERM HUP
  set +e
  if [ -z "${ca_started:-}" ]; then exit "$status"; fi
  rm -f "$active"
  [ -n "${watch_pid:-}" ] && kill "$watch_pid" 2>/dev/null
  if [ -n "${session_requested:-}" ]; then
    "$launcher" stop >/dev/null 2>&1 || failed=1
  fi
  if [ -n "${session_requested:-}" ]; then
    if [ -s "$pasta_pid" ]; then
      pid=$(cat "$pasta_pid")
      [[ "$pid" =~ ^[1-9][0-9]+$ ]] && kill "$pid" 2>/dev/null
    fi
    rm -f "$pasta_pid" "$netns_pid"
  fi
  [ -n "${mitm_pid:-}" ] && kill "$mitm_pid" 2>/dev/null && wait "$mitm_pid" 2>/dev/null
  echo "Removing the audit CA from the guest..."
  if [ -n "${trust_attempted:-}" ]; then
    guest /usr/bin/security remove-trusted-cert -d "$guest_ca" >/dev/null 2>&1 || failed=1
    guest /usr/bin/security delete-certificate -Z "$ca_hash" "$keychain" >/dev/null 2>&1 || failed=1
    after=$(inventory) || failed=1
    if grep -Fiq "$ca_hash" <<< "$after"; then failed=1; fi
  fi
  rm -f "$home/prefix/Users/Shared/.league-audit-ca.sh"
  if [ "$failed" = 0 ]; then
    rm -f "$host_ca"
  else
    echo "Audit cleanup could not be verified. Check guest trust for $ca_hash. Certificate retained at $host_ca." >&2
  fi
  if [ -f "$host_keys" ]; then
    mv "$host_keys" "$keys" && chmod 600 "$keys" || failed=1
  fi
  logs=("$log")
  if [ -s "$pcap" ] && [ -s "$keys" ]; then
    echo "Reading the pinned hosts with the clients' TLS keys..."
    if check_budget && python3 "$here/telemetry-audit-decrypt.py" "$pcap" "$keys" "$decrypted" "$log"; then
      logs+=("$decrypted")
      echo "Log: $decrypted"
    else
      failed=1
    fi
  fi
  if [ "${LEAGUE_AUDIT_KEEP_CAPTURE:-0}" = 1 ]; then
    chmod 600 "$pcap" "$keys" 2>/dev/null
  else
    rm -f "$pcap" "$keys" || failed=1  # together they hold the session's credentials in the clear
  fi
  echo "Log: $log"
  [ -f "$connections" ] && chmod 600 "$connections"
  if [ -s "$log" ] && [ -f "$connections" ]; then
    python3 "$here/telemetry-audit-summary.py" "${logs[@]}" "$connections" || failed=1
  fi
  if [ "$status" = 0 ]; then status=$failed; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

"$launcher" stop >/dev/null
ca_hash=$(python3 - "$confdir/mitmproxy-ca-cert.pem" <<'PY_HASH'
from pathlib import Path
import hashlib, ssl, sys
der = ssl.PEM_cert_to_DER_cert(Path(sys.argv[1]).read_text())
print(hashlib.sha1(der, usedforsecurity=False).hexdigest().upper())
PY_HASH
)
# Never remove a certificate that was trusted before this run.
keychain=/Library/Keychains/System.keychain
inventory() {
  guest /bin/bash -c 'if [ -f /Library/Keychains/System.keychain ]; then security find-certificate -a -Z /Library/Keychains/System.keychain; fi'
}
before=$(inventory) || { echo "Cannot inspect guest certificates" >&2; exit 1; }
if grep -Fiq "$ca_hash" <<< "$before" || [ -e "$host_ca" ] || [ -e "$host_keys" ]; then
  echo "Previous audit state present. Review guest trust and temporary files first." >&2
  exit 1
fi
ca_started=1
install -m 644 "$confdir/mitmproxy-ca-cert.pem" "$host_ca"
echo "Adding the audit CA to the guest System keychain..."
# Darling ships no System keychain, so create one. Chromium (the Riot Client UI, the
# League client UI) trusts a local root only through admin trust settings; the Riot
# Client's BoringSSL loads every System keychain certificate. Runtimes older than
# darling-lol's ocspd-less trust settings cannot store them (-2070): then only the
# keychain copy is added and the Chromium hosts show up as refusing the CA.
cat > "$home/prefix/Users/Shared/.league-audit-ca.sh" <<EOF_CA
mkdir -p /Library/Keychains
[ -f /Library/Keychains/System.keychain ] || security create-keychain -p '' /Library/Keychains/System.keychain
if security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain $guest_ca 2>/dev/null; then
  echo "  trusted as an admin root (Chromium and BoringSSL)"
else
  echo "  admin trust settings unavailable; keychain only (BoringSSL)"
fi
security find-certificate -a -Z /Library/Keychains/System.keychain | grep -Fiq "$ca_hash"
EOF_CA
trust_attempted=1
guest /bin/bash /Users/Shared/.league-audit-ca.sh || { echo "Could not add the CA to the guest keychain" >&2; exit 1; }

LEAGUE_AUDIT_LOG="$log" "$mitmdump" --set confdir="$confdir" "${mitm_mode[@]}" \
  --set ssl_insecure=false -q -s "$here/telemetry_audit_addon.py" &
mitm_pid=$!
sleep 3
kill -0 "$mitm_pid" 2>/dev/null || { mitm_pid=; echo "mitmdump did not start" >&2; exit 1; }

# Pass settings only to this launch via the unit’s private EnvironmentFile.
session_requested=1
rm -f "$pasta_pid" "$netns_pid"
if [ "$mode" = transparent ]; then
  ( umask 077; : > "$host_keys"; : > "$pcap" )
  "$launcher" _audit-start RCLOL_NETNS_HOOK="$here/audit-netns.sh" \
    LEAGUE_AUDIT_WG_CONF="$confdir/wireguard.conf" LEAGUE_AUDIT_WG_PORT="$wg_port" \
    LEAGUE_AUDIT_PASTA_PID="$pasta_pid" LEAGUE_AUDIT_NETNS_PID="$netns_pid" PASTA="$PASTA" WG="$WG" \
    LEAGUE_AUDIT_PCAP="$pcap" SSLKEYLOGFILE="$guest_keys" RCLOL_KEEP_HOST_ENV=SSLKEYLOGFILE
else
  "$launcher" _audit-start http_proxy="$proxy" https_proxy="$proxy" HTTP_PROXY="$proxy" \
    HTTPS_PROXY="$proxy" no_proxy=127.0.0.1,localhost NO_PROXY=127.0.0.1,localhost \
    RCLOL_KEEP_HOST_ENV="${proxy_vars% RCLOL_KEEP_HOST_ENV}"
fi
: > "$connections"
watch_connections &
watch_pid=$!
# `league-linux play` reads this and leaves the recorded session alone instead of
# restarting it outside the audit.
echo $$ > "$active"
echo "Recording ($mode mode) to $log. Use the client (log in, open the store, start a practice game...)."
[ -n "$duration" ] || echo "Press Ctrl+C or quit League to stop."
# Short sleeps in the background: bash runs the INT/TERM trap only between commands, so a
# foreground `sleep "$duration"` held off Ctrl+C and kill until it finished.
deadline=$(( $(date +%s) + ${duration:-0} ))
while kill -0 "$mitm_pid" 2>/dev/null; do
  sleep 2 & wait $!
  check_budget || exit 1
  case $(systemctl --user is-active "$unit" 2>/dev/null) in
    active|activating|reloading) ;;
    *) echo "The session ended."; break;;
  esac
  if [ -n "$duration" ] && [ "$(date +%s)" -ge "$deadline" ]; then break; fi
done
