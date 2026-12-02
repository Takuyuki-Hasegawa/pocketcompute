"""Start the Java worker on the PC or on an Android phone and talk to it over TCP."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

from . import adb

WORKER_DIR = Path(__file__).resolve().parent / "_worker"
CLASSES = WORKER_DIR / "classes"
ANDROID_JAR = WORKER_DIR / "worker-android.jar"
REMOTE_JAR = "/data/local/tmp/pocketcompute-worker.jar"
DEVICE_PORT = 27183
MAIN = "dev.pocketcompute.Worker"
# bracket trick: the pattern does not match the pkill command line itself
KILL_PATTERN = "'dev.pocketcompute.Worke[r]'"


class Connection:
    """One TCP connection = one task running at a time on the worker side."""

    def __init__(self, port: int):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=600)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.f = self.sock.makefile("rw", encoding="utf-8", newline="\n")

    def request(self, line: str) -> str:
        self.f.write(line + "\n")
        self.f.flush()
        reply = self.f.readline()
        if not reply:
            raise ConnectionError("worker closed the connection")
        return reply.strip()

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Worker:
    """Base: a running worker process reachable on 127.0.0.1:<port>."""

    name: str = "worker"
    port: int = 0
    cores: int = 0
    proc: subprocess.Popen | None = None

    def _wait_ready(self) -> int:
        assert self.proc and self.proc.stdout
        for _ in range(50):
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError(f"{self.name}: worker did not start. {err.strip()}")
            if line.startswith("READY"):
                _, port, cores = line.split()
                self.cores = int(cores)
                return int(port)
        raise RuntimeError(f"{self.name}: no READY line")

    def connect(self) -> Connection:
        return Connection(self.port)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def _check_built() -> None:
    if not CLASSES.exists() or not ANDROID_JAR.exists():
        raise RuntimeError("worker not built. Run: python scripts/build_worker.py")


class LocalWorker(Worker):
    """The same Java worker running on this PC (for a fair PC vs phone comparison)."""

    def __init__(self, threads: int | None = None):
        _check_built()
        java = shutil.which("javaw" if os.name == "nt" else "java") or shutil.which("java")
        if not java:
            raise RuntimeError("java not found on PATH")
        self.name = "PC"
        self.proc = subprocess.Popen([java, "-cp", str(CLASSES), MAIN, "0"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **adb.NO_WINDOW)
        self.port = self._wait_ready()
        if threads:
            self.cores = threads


class AndroidWorker(Worker):
    """Push the worker to the phone and run it with app_process (no app install needed).

    The worker lives as long as the `adb shell` session: unplugging the cable stops it.
    """

    def __init__(self, serial: str, label: str | None = None, threads: int | None = None):
        _check_built()
        self.serial = serial
        self.name = label or serial
        adb.adb("push", str(ANDROID_JAR), REMOTE_JAR, serial=serial)
        # stop a worker left over from a previous run
        adb.shell(serial, f"pkill -f {KILL_PATTERN} 2>/dev/null; true")
        self.proc = subprocess.Popen(
            [adb.find_adb(), "-s", serial, "shell",
             f"CLASSPATH={REMOTE_JAR} exec app_process /system/bin {MAIN} {DEVICE_PORT}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **adb.NO_WINDOW)
        self._wait_ready()
        self.port = int(adb.adb("forward", "tcp:0", f"tcp:{DEVICE_PORT}", serial=serial).strip())
        if threads:
            self.cores = threads

    def stop(self) -> None:
        try:
            adb.adb("forward", "--remove", f"tcp:{self.port}", serial=self.serial)
            adb.shell(self.serial, f"pkill -f {KILL_PATTERN} 2>/dev/null; true", timeout=10)
        except Exception:
            pass
        super().stop()
