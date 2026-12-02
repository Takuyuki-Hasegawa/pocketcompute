"""Build the Java worker for the PC (classes) and for Android (classes.dex inside a jar).

Needs: a JDK (javac) and Android SDK build-tools (d8).
Output: pocketcompute/_worker/classes/ and pocketcompute/_worker/worker-android.jar
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "worker" / "src"
OUT = ROOT / "pocketcompute" / "_worker"


def find_d8() -> str:
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") \
        or os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")
    names = ["d8.bat", "d8"] if os.name == "nt" else ["d8"]
    for bt in sorted(glob.glob(os.path.join(sdk, "build-tools", "*")), reverse=True):
        for n in names:
            p = os.path.join(bt, n)
            if os.path.exists(p):
                return p
    found = shutil.which("d8")
    if found:
        return found
    sys.exit("d8 not found. Install Android SDK build-tools or set ANDROID_HOME.")


def main() -> None:
    classes = OUT / "classes"
    shutil.rmtree(OUT, ignore_errors=True)
    classes.mkdir(parents=True)
    sources = [str(p) for p in SRC.rglob("*.java")]
    subprocess.run(["javac", "--release", "8", "-Xlint:-options", "-d", str(classes), *sources], check=True)
    class_files = [str(p) for p in classes.rglob("*.class")]
    jar = OUT / "worker-android.jar"
    d8 = find_d8()
    cmd = [d8, "--release", "--min-api", "21", "--output", str(jar)]
    platforms = sorted(glob.glob(os.path.join(Path(d8).parent.parent.parent, "platforms", "*", "android.jar")))
    if platforms:
        cmd += ["--lib", platforms[-1]]
    subprocess.run([*cmd, *class_files], check=True)
    print(f"built {classes} and {jar}")


if __name__ == "__main__":
    main()
