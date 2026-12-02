#!/usr/bin/env bash
# Juno installer for Gigi (I440/540 Group 7). Run ON THE ROBOT.
#
#   bash ~/juno-robot/install.sh --check     # look only, change nothing
#   bash ~/juno-robot/install.sh             # back up, then install
#   bash ~/juno-robot/install.sh --undo      # put the backed-up daemon back
#
# What it changes (and nothing else):
#   1. Adds   src/gigi/activities/juno/   (new folder: the Juno routine, gestures, pup/cat/bear faces)
#      (the faces are drawn into Assets/face/ the first time Juno starts)
#   2. Patches src/gigi/core/daemon.py     (~40 lines: the "juno" command and event relay)
#
# What it NEVER touches: Setup/, /etc, Bluetooth settings or pairing, the systemd
# service, git, the virtualenv, or motorData_calibrated.json.
set -euo pipefail

REPO="${GIGI_REPO:-/home/orangepi/Code/gigi}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DAEMON="$REPO/src/gigi/core/daemon.py"
JUNO_DIR="$REPO/src/gigi/activities/juno"
BACKUP_ROOT="$HOME/juno_backups"
MODE="${1:-install}"

say()  { printf '%s\n' "$*"; }
ok()   { printf '  [ok]   %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
fail() { printf '  [STOP] %s\n' "$*"; exit 1; }

PY="python3"
[ -x "$REPO/.venv/bin/python" ] && PY="$REPO/.venv/bin/python"
[ -x "$REPO/venv/bin/python" ] && PY="$REPO/venv/bin/python"

say "== Juno installer ($MODE) =="
say "Robot code folder: $REPO"
[ -f "$DAEMON" ] || fail "Can't find $DAEMON. Set GIGI_REPO=/path/to/gigi and rerun."
[ -f "$HERE/daemon_juno.patch" ] || fail "daemon_juno.patch missing next to install.sh."
SRC_JUNO="$HERE/juno"
[ -f "$SRC_JUNO/juno.py" ] || SRC_JUNO="$HERE/../src/gigi/activities/juno"
[ -f "$SRC_JUNO/juno.py" ] || fail "juno/juno.py missing next to install.sh."

# ---- undo ------------------------------------------------------------------
if [ "$MODE" = "--undo" ]; then
  # Newest backup whose daemon.py is the professor's original (no Juno bridge).
  LAST=""
  for d in $(ls -1d "$BACKUP_ROOT"/*/ 2>/dev/null | sort -r); do
    if [ -f "$d/daemon.py" ] && ! grep -q "JUNO_EVENT_PREFIX" "$d/daemon.py"; then LAST="$d"; break; fi
  done
  [ -n "$LAST" ] || fail "No original (pre-Juno) daemon.py backup found in $BACKUP_ROOT."
  cp "$LAST/daemon.py" "$DAEMON"
  rm -rf "$JUNO_DIR"
  ok "Restored daemon.py from $LAST and removed the Juno folder."
  say "Restart to apply: sudo reboot   (or: sudo systemctl restart gigi-bluetooth.service)"
  exit 0
fi

# ---- checks (always run) ---------------------------------------------------
say "-- Checks"
if [ -f "$REPO/motorData_calibrated.json" ]; then ok "motorData_calibrated.json present (will not be touched)"; else warn "motorData_calibrated.json not found (robot may be uncalibrated)"; fi

if grep -q "bt_ssh" "$DAEMON"; then
  ok "daemon.py is the newer version (has Bluetooth SSH support)"
else
  fail "daemon.py looks like the old Sep 28 version. The patch was made for the professor's Dec 1 daemon. Stop and send this output to Claude."
fi

ALREADY=0
if grep -q "JUNO_EVENT_PREFIX" "$DAEMON"; then
  ALREADY=1
  ok "Juno bridge is already in daemon.py"
else
  if (cd "$REPO" && patch -p1 --dry-run --silent < "$HERE/daemon_juno.patch" >/dev/null 2>&1); then
    ok "Juno patch fits this daemon.py cleanly"
  else
    fail "Juno patch does NOT fit this daemon.py (the professor's version differs). Nothing was changed. Send this output to Claude."
  fi
fi

if [ -d "$JUNO_DIR" ]; then ok "Juno folder exists (will be refreshed)"; else ok "Juno folder will be added"; fi

if [ "$MODE" = "--check" ]; then
  say "-- Check only: nothing was changed."
  exit 0
fi

# ---- install ---------------------------------------------------------------
STAMP="$(date +%Y%m%d_%H%M%S)"
BK="$BACKUP_ROOT/$STAMP"
mkdir -p "$BK"
cp "$DAEMON" "$BK/daemon.py"
[ -f "$REPO/motorData_calibrated.json" ] && cp "$REPO/motorData_calibrated.json" "$BK/"
[ -d "$JUNO_DIR" ] && cp -r "$JUNO_DIR" "$BK/juno_old"
say "-- Backup saved to $BK"

if [ "$ALREADY" = "0" ]; then
  (cd "$REPO" && patch -p1 --silent < "$HERE/daemon_juno.patch")
  ok "Patched daemon.py"
fi

mkdir -p "$JUNO_DIR"
cp "$SRC_JUNO/juno.py" "$SRC_JUNO/__init__.py" "$JUNO_DIR/"
mkdir -p "$JUNO_DIR/common"
cp "$SRC_JUNO/common/faces.py" "$SRC_JUNO/common/__init__.py" "$JUNO_DIR/common/"
ok "Copied Juno routine to $JUNO_DIR"

if "$PY" -m py_compile "$DAEMON" "$JUNO_DIR/juno.py" "$JUNO_DIR/common/faces.py"; then
  ok "Python syntax check passed"
else
  cp "$BK/daemon.py" "$DAEMON"
  fail "Syntax check failed. daemon.py was restored from the backup."
fi

say ""
if [ "$ALREADY" = "1" ]; then
  say "Updated Juno. The daemon was already patched, so NO reboot is needed."
  say "On the website: Juno Operator -> Stop Juno (if running) -> Start Juno."
else
  say "Installed. To load the new daemon, restart once:"
  say "    sudo reboot"
  say "Then reconnect the website over Bluetooth, open Juno Operator, and press Start Juno."
fi
say "To undo later: bash $HERE/install.sh --undo"
