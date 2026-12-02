"""Drive Termux from the PC, so the phone needs no typing at all.

This works with the GitHub build of Termux (https://github.com/termux/termux-app/releases),
which is debuggable: `adb shell run-as com.termux` then runs commands as the Termux app,
with its Python and packages. (The F-Droid / Play builds are not debuggable; with those,
run `curl -fsSL http://127.0.0.1:8765/setup.sh | sh` inside Termux instead.)
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from . import adb

PKG = "com.termux"
FILES = "/data/data/com.termux/files"
TX = "/data/local/tmp/pocketcompute-tx.sh"
WORKER_REMOTE = "/data/local/tmp/pocketcompute-pyworker.py"
HERE = Path(__file__).resolve().parent

# run a command inside the Termux environment (its PATH, HOME and exec wrapper)
_TX_SCRIPT = f"""P={FILES}
exec $P/usr/bin/env -i HOME=$P/home PREFIX=$P/usr TMPDIR=$P/usr/tmp LANG=en_US.UTF-8 \\
  PATH=$P/usr/bin LD_PRELOAD=$P/usr/lib/libtermux-exec.so $P/usr/bin/bash -c "$1"
"""


def _push_text(serial: str, text: str, remote: str) -> None:
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".sh", newline="\n", encoding="utf-8") as f:
        f.write(text)
    try:
        adb.adb("push", f.name, remote, serial=serial)
    finally:
        Path(f.name).unlink(missing_ok=True)


def _run_as(serial: str, command: str) -> str:
    # single quotes inside `command` are not supported; keep commands simple
    return adb.shell(serial, f"run-as {PKG} sh {TX} '{command}'", timeout=60)


def available(serial: str) -> bool:
    """Termux installed, debuggable (run-as works), bootstrapped and with Python."""
    _push_text(serial, _TX_SCRIPT, TX)
    try:
        return "python" in _run_as(serial, "command -v python")
    except adb.AdbError:
        return False


def stop_worker(serial: str) -> None:
    # quoted bracket pattern: matches the worker but neither this command line nor a file glob
    _run_as(serial, 'pkill -f "pocketcompute/pyworke[r]" ; true')


def start_worker(serial: str) -> subprocess.Popen | None:
    """Copy pyworker.py into Termux and start it; returns the adb process (lives while plugged in)."""
    if not available(serial):
        return None
    adb.adb("push", str(HERE / "pyworker.py"), WORKER_REMOTE, serial=serial)
    _run_as(serial, f"mkdir -p ~/pocketcompute && cp {WORKER_REMOTE} ~/pocketcompute/pyworker.py")
    stop_worker(serial)
    return subprocess.Popen(
        [adb.find_adb(), "-s", serial, "shell", f"run-as {PKG} sh {TX} 'exec python -u ~/pocketcompute/pyworker.py --once'"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **adb.NO_WINDOW)
