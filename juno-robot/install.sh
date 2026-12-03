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
MODE="install"
HOME_ON=1
for a in "$@"; do
  case "$a" in
    --check|--undo) MODE="$a" ;;
    --no-home) HOME_ON=0 ;;
  esac
done
HOME_FLAG="$REPO/.juno_home"           # read by the daemon; writable by orangepi and root
OLD_HOME_FLAG="$REPO/data/juno/home_activity"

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
  rm -f "$HOME_FLAG" "$OLD_HOME_FLAG" 2>/dev/null || true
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

# The daemon must end up as exactly: professor's original daemon.py + our patch.
# If it already has a Juno bridge (any version), rebuild from the ORIGINAL kept
# in ~/juno_backups by the first install; never patch on top of an older patch.
PATCH_BASE="$DAEMON"
if grep -q "JUNO_EVENT_PREFIX" "$DAEMON"; then
  ORIG=""
  for d in $(ls -1d "$BACKUP_ROOT"/*/ 2>/dev/null | sort -r); do
    if [ -f "$d/daemon.py" ] && ! grep -q "JUNO_EVENT_PREFIX" "$d/daemon.py"; then ORIG="$d/daemon.py"; break; fi
  done
  [ -n "$ORIG" ] || fail "Juno bridge found, but no original daemon.py backup in $BACKUP_ROOT. Nothing was changed. Send this output to Claude."
  PATCH_BASE="$ORIG"
fi
TMP_D="$(mktemp)"
cp "$PATCH_BASE" "$TMP_D"
if ! { patch --silent "$TMP_D" < "$HERE/daemon_juno.patch" >/dev/null 2>&1 && "$PY" -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$TMP_D" 2>/dev/null; }; then
  rm -f "$TMP_D"
  fail "Juno patch does NOT fit this daemon.py (the professor's version differs). Nothing was changed. Send this output to Claude."
fi
if cmp -s "$TMP_D" "$DAEMON"; then
  DAEMON_STATE="current"
  rm -f "$TMP_D"
  ok "daemon.py already has this Juno bridge"
elif [ "$PATCH_BASE" = "$DAEMON" ]; then
  DAEMON_STATE="new"
  ok "Juno patch fits cleanly"
else
  DAEMON_STATE="upgrade"
  ok "Juno bridge will be updated (rebuilt from the original in $PATCH_BASE)"
fi

if [ "$HOME_ON" = "1" ]; then ok "Juno will be the power-on activity (instead of Gigi's alive mode)"; else ok "Power-on activity unchanged (--no-home)"; fi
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

# 1) Juno files (a new folder, nothing of the professor's)
mkdir -p "$JUNO_DIR/common"
cp "$SRC_JUNO/juno.py" "$SRC_JUNO/__init__.py" "$JUNO_DIR/"
cp "$SRC_JUNO/common/faces.py" "$SRC_JUNO/common/listener.py" "$SRC_JUNO/common/sip.py" "$SRC_JUNO/common/__init__.py" "$JUNO_DIR/common/"
ok "Copied Juno routine to $JUNO_DIR"

# 2) daemon (only after the Juno files are in place)
if [ "$DAEMON_STATE" != "current" ]; then
  cp "$TMP_D" "$DAEMON"
  rm -f "$TMP_D"
  ok "Patched daemon.py ($DAEMON_STATE)"
fi

# Syntax check that only reads (py_compile would try to write root-owned __pycache__ folders).
syntax_ok() { "$PY" -c 'import ast, sys
for f in sys.argv[1:]:
    ast.parse(open(f, encoding="utf-8").read(), f)' "$@" 2>/dev/null; }

if syntax_ok "$DAEMON" "$JUNO_DIR/juno.py" "$JUNO_DIR"/common/*.py; then
  ok "Python syntax check passed"
else
  cp "$BK/daemon.py" "$DAEMON"
  fail "Syntax check failed. daemon.py was restored from the backup."
fi

# 3) power-on choice (never fatal)
if [ "$HOME_ON" = "1" ]; then
  if echo juno > "$HOME_FLAG" 2>/dev/null; then
    ok "Juno set as the power-on activity"
  else
    warn "Could not write $HOME_FLAG. Pick 'Start Juno' under Operator > Settings after the reboot instead."
  fi
fi

say ""
if [ "$DAEMON_STATE" = "current" ]; then
  say "Updated Juno. The daemon was already up to date, so NO reboot is needed."
  say "On the website: Juno Operator -> Stop Juno (if running) -> Start Juno."
else
  say "Installed. The daemon changed, so restart once:"
  say "    sudo reboot"
  say "After about a minute Juno says \"Hi! I'm Juno.\" Then reconnect the website over Bluetooth."
fi
say "To undo later: bash $HERE/install.sh --undo"
