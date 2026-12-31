#!/bin/sh
# Run only from the root-owned NingBridge launchd installation. Never reload pf.conf.
set -eu
umask 077
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
base='/Library/Application Support/NingBridge'
anchor='com.apple/org.ningbridge.direct'
token=/var/run/org.ningbridge.direct.token
ready=/var/run/org.ningbridge.direct.ready
rules="$base/direct.pf"

test "$(id -u)" = 0
test "$(stat -f %u:%Lp "$base")" = 0:700
test "$(stat -f %u:%Lp "$rules")" = 0:600
test ! -L "$base" && test ! -L "$rules" || exit 1
if test -f "$ready"; then unlink "$ready"; fi
# Require the existing macOS wildcard, rather than modifying the root ruleset.
pfctl -sr 2>/dev/null | grep -Fq 'anchor "com.apple/*"'
pfctl -q -n -a "$anchor" -f "$rules"
pfctl -q -a "$anchor" -f "$rules"
test "$(pfctl -a "$anchor" -sr 2>/dev/null | grep -c 'block drop in quick')" -eq 4
test "$(pfctl -a "$anchor" -t nbtrusted -T show 2>/dev/null | wc -l | tr -d ' ')" -eq 2
# Acquire only our own reference. Never turn off other clients' packet filters.
if ! test -s "$token"; then
    result=$(pfctl -E 2>&1)
    number=$(printf '%s\n' "$result" | awk '/Token[[:space:]]*:/ {print $NF}')
    case "$number" in ''|*[!0-9]*) exit 1 ;; esac
    printf '%s\n' "$number" > "$token"
fi
pfctl -s info 2>/dev/null | grep -q 'Status: Enabled'
printf 'ok\n' > "$ready"
chmod 644 "$ready"
