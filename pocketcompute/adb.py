"""Thin wrapper around the adb command: find devices, read device info and live metrics."""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
from dataclasses import dataclass


class AdbError(RuntimeError):
    pass


# no console window flashes when called from a windowless app (pythonw)
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def find_adb() -> str:
    """Locate adb: $POCKETCOMPUTE_ADB, PATH, then the usual Android SDK locations."""
    env = os.environ.get("POCKETCOMPUTE_ADB")
    if env:
        return env
    found = shutil.which("adb")
    if found:
        return found
    exe = "adb.exe" if os.name == "nt" else "adb"
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk"),
             os.path.expanduser("~/Library/Android/sdk"), os.path.expanduser("~/Android/Sdk")]
    for r in roots:
        if r and os.path.exists(os.path.join(r, "platform-tools", exe)):
            return os.path.join(r, "platform-tools", exe)
    raise AdbError("adb not found. Install Android platform-tools or set POCKETCOMPUTE_ADB.")


def adb(*args: str, serial: str | None = None, timeout: float = 30) -> str:
    cmd = [find_adb()] + (["-s", serial] if serial else []) + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       **NO_WINDOW)
    if r.returncode != 0:
        raise AdbError(f"{' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def shell(serial: str, command: str, timeout: float = 30) -> str:
    return adb("shell", command, serial=serial, timeout=timeout)


@dataclass
class Device:
    serial: str
    state: str          # "device", "unauthorized", "offline", ...
    model: str = ""

    @property
    def ready(self) -> bool:
        return self.state == "device"


def devices() -> list[Device]:
    out = adb("devices", "-l")
    result = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        result.append(Device(parts[0], parts[1], model))
    return result


def info(serial: str) -> dict:
    """Static facts about the device, read in one adb round trip."""
    script = (
        "getprop ro.product.manufacturer; getprop ro.product.model; getprop ro.build.version.release; "
        "getprop ro.build.version.sdk; getprop ro.soc.model; getprop ro.board.platform; "
        "getprop ro.product.cpu.abi; nproc; grep MemTotal /proc/meminfo; "
        "cat /sys/devices/system/cpu/cpu*/cpufreq/cpuinfo_max_freq 2>/dev/null | tr '\\n' ' '"
    )
    lines = shell(serial, script).splitlines() + [""] * 10
    freqs = [int(f) // 1000 for f in lines[9].split() if f.isdigit()]
    mem_kb = int(lines[8].split()[1]) if lines[8].strip() else 0
    return {
        "manufacturer": lines[0].strip(), "model": lines[1].strip(),
        "android": lines[2].strip(), "sdk": lines[3].strip(),
        "soc": lines[4].strip() or lines[5].strip(), "abi": lines[6].strip(),
        "cores": int(lines[7]) if lines[7].strip().isdigit() else 0,
        "mem_gb": round(mem_kb / 1024 / 1024, 1),
        "max_mhz_per_core": freqs,
    }


def _cpu_times(text: str) -> tuple[int, int]:
    for line in text.splitlines():
        if line.startswith("cpu "):
            v = [int(x) for x in line.split()[1:]]
            idle = v[3] + (v[4] if len(v) > 4 else 0)
            return sum(v), idle
    raise AdbError("could not read /proc/stat")


class PhoneMonitor:
    """CPU usage (from /proc/stat deltas), current clocks and temperature of a phone."""

    def __init__(self, serial: str):
        self.serial = serial
        self._prev: tuple[int, int] | None = None

    def sample(self) -> dict:
        script = (
            "cat /proc/stat | head -1; echo ---; "
            "cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq 2>/dev/null | tr '\\n' ' '; echo; echo ---; "
            "dumpsys battery | grep -E 'temperature|level'; echo ---; "
            "cat /sys/class/thermal/thermal_zone*/temp 2>/dev/null | tr '\\n' ' '"
        )
        stat, freq, batt, zones = (shell(self.serial, script, timeout=10).split("---") + ["", "", "", ""])[:4]
        total, idle = _cpu_times(stat)
        usage = None
        if self._prev:
            dt, di = total - self._prev[0], idle - self._prev[1]
            usage = round(100 * (dt - di) / dt, 1) if dt > 0 else 0.0
        self._prev = (total, idle)
        b = dict(l.strip().split(": ", 1) for l in batt.strip().splitlines() if ": " in l)
        temps = [int(t) for t in zones.split() if t.lstrip("-").isdigit()]
        # thermal zones report millidegrees on most phones; ignore obviously invalid readings
        temps_c = [t / 1000 for t in temps if 1000 < t < 150000]
        return {
            "cpu_percent": usage,
            "mhz": [int(f) // 1000 for f in freq.split() if f.isdigit()],
            "battery_c": int(b["temperature"]) / 10 if "temperature" in b else None,
            "battery_level": int(b["level"]) if "level" in b else None,
            "max_zone_c": max(temps_c) if temps_c else None,
        }


def compute_mode(serial: str, screen_off: bool = False) -> None:
    """Prepare a plugged-in phone to compute (no root needed).

    - stay awake while on USB power (Android turns this off by itself once unplugged)
    - stop cached background apps so they do not take CPU time
    - optionally turn the screen off to cut heat
    """
    cmds = ["svc power stayon usb", "am kill-all"]
    if screen_off:
        cmds.append("input keyevent KEYCODE_SLEEP")
    shell(serial, "; ".join(cmds) + "; true", timeout=15)


def compute_mode_off(serial: str) -> None:
    shell(serial, "svc power stayon false; true", timeout=10)


def kill_children_on_exit() -> None:
    """Windows: put this process in a job object that kills every child process when we exit.

    Covers crashes and force-quit too, so no java / python worker / adb process is left behind.
    """
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in
                    ("Read", "Write", "Other", "ReadT", "WriteT", "OtherT")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("Basic", BASIC), ("Io", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return
    info = EXTENDED()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(k32.GetCurrentProcess()))
    globals()["_JOB_HANDLE"] = job  # keep the handle open for the life of this process
