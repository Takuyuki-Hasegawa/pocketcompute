"""PocketCompute Python worker.

Runs arbitrary Python functions sent by the PocketCompute server.
Single file, standard library only (cloudpickle optional), so it can be copied
to Termux on a phone as-is.

    python pyworker.py --device "Redmi Note 9S" --procs 8

Each process keeps one TCP connection to the server (127.0.0.1:8766; on a phone
this is carried over USB by `adb reverse`) and retries every 2 s while the PC
is not connected, so the phone joins automatically whenever it is plugged in.

How functions travel: the server sends the source of the module that defines
the function (cached by hash) plus the function's name. Executing source instead
of unpickling bytecode keeps PC and phone working even when their Python
versions differ. Arguments and results use plain pickle (protocol 4).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import pickle
import socket
import subprocess
import sys
import time
import traceback
import types

PORT = 8766


def _model() -> str:
    try:
        out = subprocess.run(["getprop", "ro.product.model"], capture_output=True, text=True, timeout=5)
        if out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return socket.gethostname()


def _install_stub() -> None:
    """User scripts do `from pocketcompute import PocketExecutor` at the top.

    Workers (phones especially) do not have the package, and must never submit
    jobs themselves, so they get a placeholder module instead.
    """
    if isinstance(sys.modules.get("pocketcompute"), types.ModuleType) and \
            getattr(sys.modules["pocketcompute"], "_pocket_stub", False):
        return

    class PocketExecutor:  # noqa: D401 - placeholder
        def __init__(self, *a, **k):
            raise RuntimeError("PocketExecutor cannot be used inside a task "
                               "(put the job code under `if __name__ == '__main__':`)")

    stub = types.ModuleType("pocketcompute")
    stub._pocket_stub = True
    stub.PocketExecutor = PocketExecutor
    stub.ServerNotRunning = RuntimeError
    sys.modules["pocketcompute"] = stub


class Runner:
    def __init__(self) -> None:
        self.modules: dict[str, types.ModuleType] = {}
        self.sources: dict[str, str] = {}

    def function(self, msg: dict):
        if msg.get("pkl"):
            import cloudpickle  # noqa: F401  (needed by pickle.loads for cloudpickled functions)
            return pickle.loads(base64.b64decode(msg["pkl"]))
        mod = msg["mod"]
        h = mod["hash"]
        if mod.get("src") is not None:
            self.sources[h] = mod["src"]
        if h not in self.modules:
            if h not in self.sources:
                raise LookupError(f"NEED_SOURCE {h}")
            if mod.get("dir") and os.path.isdir(mod["dir"]) and mod["dir"] not in sys.path:
                sys.path.insert(0, mod["dir"])  # lets helper imports work on the PC
            _install_stub()
            m = types.ModuleType("__pocket__")
            m.__file__ = mod.get("file") or "<pocket>"
            exec(compile(self.sources[h], m.__file__, "exec"), m.__dict__)
            self.modules[h] = m
        m = self.modules[h]
        # pickled arguments that reference classes in the user's script look them up here
        sys.modules[mod.get("name") or "__main__"] = m
        obj = m
        for part in msg["fn"].split("."):
            obj = getattr(obj, part)
        return obj


def serve_forever(device: str, host: str, port: int, once: bool = False) -> None:
    """once=True (workers started by the server): give up if the server cannot be reached for ~10 s,
    and exit when the connection ends. A phone worker left behind must not keep knocking on an
    `adb reverse` port with nobody listening: that can hang the adb daemon on the PC."""
    runner = Runner()
    failures = 0
    while True:
        try:
            sock = socket.create_connection((host, port), timeout=5)
            failures = 0
        except OSError:
            failures += 1
            if once and failures >= 5:
                return
            time.sleep(2)
            continue
        sock.settimeout(None)
        f = sock.makefile("rw", encoding="utf-8", newline="\n")
        try:
            f.write(json.dumps({"hello": {"device": device, "pid": os.getpid(),
                                          "py": "%d.%d" % sys.version_info[:2]}}) + "\n")
            f.flush()
            for line in f:
                msg = json.loads(line)
                if msg.get("exit"):
                    return
                t0 = time.perf_counter()
                try:
                    fn = runner.function(msg)
                    args = pickle.loads(base64.b64decode(msg["arg"]))
                    val = fn(*args)
                    reply = {"id": msg["id"], "ok": True,
                             "val": base64.b64encode(pickle.dumps(val, protocol=4)).decode()}
                except LookupError as e:
                    reply = {"id": msg["id"], "ok": False, "need": str(e).split()[-1]}
                except BaseException:
                    reply = {"id": msg["id"], "ok": False, "err": traceback.format_exc(limit=8)}
                reply["us"] = int((time.perf_counter() - t0) * 1e6)
                f.write(json.dumps(reply) + "\n")
                f.flush()
        except (OSError, ValueError):
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass
        if once:
            return
        time.sleep(1)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--device", default=None, help="name shown on the dashboard (default: phone model)")
    p.add_argument("--procs", type=int, default=os.cpu_count() or 1)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--once", action="store_true", help="exit when the server goes away (used by the server)")
    a = p.parse_args()
    device = a.device or _model()
    if a.child or a.procs <= 1:
        serve_forever(device, a.host, a.port, once=a.once)
        return
    # one OS process per core (the GIL prevents threads from using several cores)
    children = [subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child", "--device", device,
                                  "--host", a.host, "--port", str(a.port)] + (["--once"] if a.once else []))
                for _ in range(a.procs)]
    print(f"PocketCompute worker '{device}': {a.procs} processes, waiting for the PC on {a.host}:{a.port}",
          flush=True)
    try:
        for c in children:
            c.wait()
    except KeyboardInterrupt:
        for c in children:
            c.terminate()


if __name__ == "__main__":
    main()
