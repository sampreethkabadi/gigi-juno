# Installing Juno on Gigi (Bluetooth only)

This installs Juno on the robot **without touching anything Bluetooth-related**. No git, no `Setup/`, no `/etc`, no service files, no pairing settings, and no calibration file.

It changes exactly three things:

1. Adds `src/gigi/activities/juno/`: the Juno routine, gestures, faces, keyword listener and sip check (a new folder).
2. Patches `src/gigi/core/daemon.py` (about 60 lines): the `juno` command, the event relay to the website, and the option to make Juno the power-on activity.
3. Creates `data/juno/home_activity`, so the robot starts Juno instead of Gigi's alive mode at power-on. Use `--no-home` to skip this; delete the file, or pick "Start Gigi" on the website, to switch back.

Upgrading from an earlier Juno install re-applies the full patch to the professor's original `daemon.py` (kept in `~/juno_backups` by the first install). It never patches on top of an older patch.

`install.sh --check` looks without changing anything. The installer backs up first and can undo.

## Steps

On the Mac, open the Bluetooth SSH tunnel (the professor's tool), then copy the bundle over it:

```bash
python tools/bt_ssh.py --name gigi-XXX          # leave running; tunnel on localhost:2222
scp -P 2222 juno-robot.tar.gz orangepi@127.0.0.1:~
ssh -p 2222 orangepi@127.0.0.1
```

On the robot:

```bash
tar xzf juno-robot.tar.gz
bash ~/juno-robot/install.sh --check     # read-only; paste the output if anything says STOP
bash ~/juno-robot/install.sh
sudo reboot
```

After the reboot, reconnect the website over Bluetooth, then go to Juno Operator → Start Juno.

Undo: `bash ~/juno-robot/install.sh --undo`, then `sudo reboot`.

## If the professor runs his fleet updater on this robot again

His updater rewrites `daemon.py` with his version, which removes the Juno bridge. The Juno folder survives because his updater only replaces his own files. Afterwards the website shows "Unknown command: juno". Run the installer again (check first) and reboot.

## Build the bundle (laptop, from the repo root)

```bash
tar czf juno-robot.tar.gz --exclude='__pycache__' --transform 's,^juno/,juno-robot/juno/,' \
    juno-robot/install.sh juno-robot/daemon_juno.patch juno-robot/README.md \
    -C src/gigi/activities juno/juno.py juno/__init__.py juno/common
```

## Quick update (only Juno's Python files changed)

When a change touches only `juno.py` or `common/*.py` (for example the Live Mic tab), there's no need to reinstall or reboot. With the Bluetooth SSH tunnel open:

```bash
scp -P 2222 src/gigi/activities/juno/juno.py orangepi@127.0.0.1:/home/orangepi/Code/gigi/src/gigi/activities/juno/
scp -P 2222 src/gigi/activities/juno/common/*.py orangepi@127.0.0.1:/home/orangepi/Code/gigi/src/gigi/activities/juno/common/
```

Then press Stop Juno and Start Juno on the website. Juno loads the new files when it starts.
