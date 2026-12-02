"""PocketCompute server: keeps devices connected, runs jobs from client code, serves the dashboard.

    python -m pocketcompute serve

Ports (all on 127.0.0.1):
  8765  dashboard (HTTP) + /pyworker.py and /setup.sh for Termux
  8766  Python workers connect here (PC processes, and phones through `adb reverse`)
  8767  client code (PocketExecutor) submits jobs here

Phones are picked up automatically: plug one in and it joins, unplug it and its
unfinished tasks go back to the queue for the other devices.
"""
from __future__ import annotations

import base64
import collections
import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import adb, termux
from .workers import AndroidWorker, Connection, LocalWorker

HTTP_PORT, WORKER_PORT, CLIENT_PORT = 8765, 8766, 8767
HERE = Path(__file__).resolve().parent
PC = "PC"


# ---------------------------------------------------------------- jobs

@dataclass
class Job:
    id: int
    kind: str                 # "java" (built-in tasks) or "py" (Python functions)
    items: list               # java: list of arg tuples; py: list of base64 pickled arg tuples
    spec: dict                # java: {"name"}; py: {"mod", "fn", "pkl"}
    where: str = "all"        # all | pc | phone
    out: "collections.deque" = field(default_factory=collections.deque)
    cond: threading.Condition = field(default_factory=threading.Condition)
    remaining: int = 0
    done_by: dict = field(default_factory=lambda: collections.Counter())
    busy_by: dict = field(default_factory=lambda: collections.Counter())
    start: float = field(default_factory=time.time)
    end: float | None = None
    failed: str | None = None

    def allows(self, device: str) -> bool:
        return self.where == "all" or (self.where == "pc") == (device == PC)


@dataclass
class Item:
    job: Job
    index: int


class Hub:
    """Shared queues + live statistics. Every worker slot pulls from here."""

    def __init__(self) -> None:
        self.lock = threading.Condition()
        self.queues: dict[str, collections.deque[Item]] = {"java": collections.deque(), "py": collections.deque()}
        self.jobs: dict[int, Job] = {}
        self.next_job = 1
        self.devices: dict[str, dict] = {}   # name -> live stats
        # bumped whenever a device's Python workers are restarted or it is unplugged:
        # connections from an older generation stop taking tasks (they may point to dead processes)
        self.generation: collections.Counter = collections.Counter()
        self.history: list[dict] = []        # finished jobs
        self.saved_s = 0.0                   # estimated time saved by phones, this session
        self.started = time.time()
        # last 2 minutes of per-device metrics, so the charts window opens with history already drawn
        self.history_metrics: collections.deque = collections.deque(maxlen=150 * 4)

    # -- devices
    def device(self, name: str) -> dict:
        d = self.devices.get(name)
        if d is None:
            d = self.devices[name] = {"name": name, "kind": "pc" if name == PC else "phone",
                                      "slots": collections.Counter(), "busy": 0, "tasks": 0,
                                      "busy_s": 0.0, "metrics": {}, "connected": True}
        return d

    def slot_added(self, name: str, kind: str) -> None:
        with self.lock:
            d = self.device(name)
            d["slots"][kind] += 1
            d["connected"] = True

    def slot_removed(self, name: str, kind: str) -> None:
        with self.lock:
            d = self.device(name)
            d["slots"][kind] -= 1
            if sum(d["slots"].values()) <= 0 and name != PC:
                d["connected"] = False

    # -- jobs
    def submit(self, job: Job) -> Job:
        with self.lock:
            job.id = self.next_job
            self.next_job += 1
            job.remaining = len(job.items)
            self.jobs[job.id] = job
            # hand out from the end of the list first? no: keep user order, pull balances speed
            for i in range(len(job.items)):
                self.queues[job.kind].append(Item(job, i))
            self.lock.notify_all()
        if not job.items:
            self._finish(job)
        return job

    def take(self, kind: str, device: str, alive) -> Item | None:
        with self.lock:
            while alive():
                q = self.queues[kind]
                for idx, it in enumerate(q):
                    if it.job.failed is None and it.job.allows(device):
                        del q[idx]
                        self.device(device)["busy"] += 1
                        return it
                # drop items of failed jobs
                if any(it.job.failed for it in q):
                    self.queues[kind] = collections.deque(it for it in q if not it.job.failed)
                self.lock.wait(timeout=1.0)
            return None

    def requeue(self, item: Item, device: str) -> None:
        with self.lock:
            self.device(device)["busy"] -= 1
            self.queues[item.job.kind].appendleft(item)
            self.lock.notify_all()

    def complete(self, item: Item, device: str, ok: bool, value, micros: int) -> None:
        job = item.job
        with self.lock:
            d = self.device(device)
            d["busy"] -= 1
            if ok:
                d["tasks"] += 1
                d["busy_s"] += micros / 1e6
                job.done_by[device] += 1
                job.busy_by[device] += micros / 1e6
            job.remaining -= 1
        with job.cond:
            job.out.append({"i": item.index, "ok": ok, "val": value, "dev": device} if ok
                           else {"i": item.index, "ok": False, "err": value, "dev": device})
            job.cond.notify_all()
        if not ok:
            job.failed = str(value)[:2000]
        if job.remaining <= 0 or job.failed:
            self._finish(job)

    def _finish(self, job: Job) -> None:
        with self.lock:
            if job.end is not None:
                return
            job.end = time.time()
            rep = self.report(job)
            self.history.append(rep)
            self.history[:] = self.history[-50:]
            self.saved_s += rep["saved_s"] or 0.0
            self.jobs.pop(job.id, None)
        with job.cond:
            job.out.append({"done": True, "report": rep, "error": job.failed})
            job.cond.notify_all()

    def report(self, job: Job) -> dict:
        wall = (job.end or time.time()) - job.start
        pc = job.done_by.get(PC, 0)
        phones = sum(v for k, v in job.done_by.items() if k != PC)
        total = pc + phones
        # PC-only estimate: during this job the PC finished `pc` items in `wall` seconds,
        # so all items would have taken wall * total / pc. The difference is what phones saved.
        saved = wall * phones / pc if pc and phones else None
        return {"job": job.id, "kind": job.kind, "name": job.spec.get("name") or job.spec.get("fn"),
                "items": len(job.items), "done": total, "wall_s": round(wall, 2),
                "by_device": dict(job.done_by), "phone_share": round(phones / total, 3) if total else 0,
                "saved_s": round(saved, 2) if saved is not None else None,
                "pc_only_est_s": round(wall + saved, 2) if saved is not None else None}

    def snapshot(self) -> dict:
        with self.lock:
            running = [self.report(j) for j in self.jobs.values()]
            devs = []
            for d in self.devices.values():
                devs.append({**{k: v for k, v in d.items() if k != "slots"},
                             "slots": dict(d["slots"]), "busy_s": round(d["busy_s"], 1)})
            done_pc = self.devices.get(PC, {}).get("tasks", 0)
            done_ph = sum(d["tasks"] for d in self.devices.values() if d["kind"] == "phone")
            return {"t": time.time(), "devices": devs, "running": running, "history": self.history[-10:],
                    "saved_s": round(self.saved_s + sum((r["saved_s"] or 0) for r in running), 1),
                    "phone_share": round(done_ph / (done_pc + done_ph), 3) if done_pc + done_ph else 0,
                    "tasks": done_pc + done_ph, "uptime_s": round(time.time() - self.started)}


HUB = Hub()


# ---------------------------------------------------------------- worker slots

def java_slot(worker, device: str, alive) -> None:
    """One connection to a Java worker = one task at a time."""
    HUB.slot_added(device, "java")
    try:
        conn: Connection = worker.connect()
    except OSError:
        HUB.slot_removed(device, "java")
        return
    try:
        while True:
            it = HUB.take("java", device, alive)
            if it is None:
                return
            args = it.job.items[it.index]
            line = " ".join(["TASK", str(it.index), it.job.spec["name"], *map(str, args)])
            try:
                reply = conn.request(line).split(" ", 3)
            except (OSError, ConnectionError):
                HUB.requeue(it, device)
                return
            if reply[0] == "DONE":
                HUB.complete(it, device, True, int(reply[2]), int(reply[3]))
            else:
                HUB.complete(it, device, False, " ".join(reply), 0)
    finally:
        conn.close()
        HUB.slot_removed(device, "java")


class PyWorkerHandler(socketserver.StreamRequestHandler):
    """A Python worker process connected to us; this thread is its slot."""

    def handle(self) -> None:
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        hello = json.loads(self.rfile.readline() or b"{}").get("hello")
        if not hello:
            return
        device = hello["device"] if hello["device"] != "PC" else PC
        known: set[str] = set()   # module sources this process already has
        HUB.slot_added(device, "py")
        gen = HUB.generation[device]
        alive = lambda: not getattr(self.server, "closing", False) and HUB.generation[device] == gen
        try:
            while True:
                it = HUB.take("py", device, alive)
                if it is None:
                    return
                spec = it.job.spec
                msg = {"id": it.index, "fn": spec.get("fn"), "pkl": spec.get("pkl"), "arg": it.job.items[it.index]}
                if spec.get("mod"):
                    mod = dict(spec["mod"])
                    if mod["hash"] in known:
                        mod["src"] = None
                    msg["mod"] = mod
                try:
                    self.wfile.write((json.dumps(msg) + "\n").encode())
                    self.wfile.flush()
                    line = self.rfile.readline()
                    if not line:
                        raise ConnectionError
                    rep = json.loads(line)
                except (OSError, ConnectionError, ValueError):
                    HUB.requeue(it, device)
                    return
                if spec.get("mod"):
                    known.add(spec["mod"]["hash"])
                if rep.get("need"):
                    known.discard(rep["need"])
                    HUB.requeue(it, device)
                    continue
                HUB.complete(it, device, rep["ok"], rep.get("val") if rep["ok"] else rep.get("err"), rep.get("us", 0))
        finally:
            HUB.slot_removed(device, "py")


class ThreadingTCP(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False   # a second server must fail to start, not share the port


class ExclusiveHTTP(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False   # on Windows, SO_REUSEADDR would let two servers bind the same port


# ---------------------------------------------------------------- clients (PocketExecutor)

class ClientHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        for line in self.rfile:
            req = json.loads(line)
            if req.get("op") == "status":
                self._send(HUB.snapshot())
                continue
            if req.get("op") != "map":
                self._send({"error": "unknown op"})
                continue
            job = HUB.submit(Job(0, req["kind"], req["items"], req["spec"], req.get("where", "all")))
            while True:
                with job.cond:
                    while not job.out:
                        job.cond.wait(timeout=1.0)
                    msgs = list(job.out)
                    job.out.clear()
                for m in msgs:
                    self._send(m)
                if any(m.get("done") for m in msgs):
                    break

    def _send(self, obj) -> None:
        self.wfile.write((json.dumps(obj) + "\n").encode())
        self.wfile.flush()


# ---------------------------------------------------------------- devices: PC + phones

class DeviceManager:
    def __init__(self, compute_mode: bool, screen_off: bool, pc_py_procs: int) -> None:
        self.compute_mode = compute_mode
        self.screen_off = screen_off
        self.pc_py_procs = pc_py_procs
        self.phones: dict[str, dict] = {}     # serial -> {worker, name, alive, monitor}
        self.pc_java = None
        self.pc_py = None
        self.stop = threading.Event()

    def start_pc(self) -> None:
        self.pc_java = LocalWorker()
        for _ in range(self.pc_java.cores):
            threading.Thread(target=java_slot, args=(self.pc_java, PC, lambda: not self.stop.is_set()),
                             daemon=True).start()
        # one process per slot, started directly so that stopping the server stops every one of them
        self.pc_py = [subprocess.Popen([sys.executable, str(HERE / "pyworker.py"), "--child", "--once", "--device", PC,
                                        "--port", str(WORKER_PORT)], stdout=subprocess.DEVNULL, **adb.NO_WINDOW)
                      for _ in range(self.pc_py_procs)]
        HUB.device(PC)

    def add_phone(self, dev: adb.Device) -> None:
        serial = dev.serial
        name = adb.shell(serial, "getprop ro.product.model").strip() or serial
        print(f"[+] {name} ({serial}) connected", flush=True)
        # stop workers a previous run may have left on the phone *before* opening the reverse ports:
        # leftovers retrying through `adb reverse` can hang the adb daemon
        try:
            termux.stop_worker(serial)
        except Exception:
            pass
        # reverse ports: phone's localhost:8765/8766 reach this PC (Termux worker and its setup)
        for port in (HTTP_PORT, WORKER_PORT):
            adb.adb("reverse", f"tcp:{port}", f"tcp:{port}", serial=serial)
        if self.compute_mode:
            adb.compute_mode(serial, screen_off=self.screen_off)
        entry = {"name": name, "alive": True, "monitor": adb.PhoneMonitor(serial)}
        self.phones[serial] = entry
        HUB.device(name)["connected"] = True
        try:
            w = AndroidWorker(serial, label=name)
            entry["worker"] = w
            for _ in range(w.cores):
                threading.Thread(target=java_slot, args=(w, name, lambda e=entry: e["alive"] and not self.stop.is_set()),
                                 daemon=True).start()
        except Exception as e:  # Java worker is optional; Termux worker may still join
            print(f"    java worker failed on {name}: {e}", flush=True)
        try:
            HUB.generation[name] += 1
            entry["termux"] = termux.start_worker(serial)
            if entry["termux"]:
                print(f"    Python worker started in Termux on {name}", flush=True)
        except Exception as e:
            print(f"    Termux worker not started on {name}: {e}", flush=True)

    def remove_phone(self, serial: str) -> None:
        entry = self.phones.pop(serial)
        HUB.generation[entry["name"]] += 1
        entry["alive"] = False
        print(f"[-] {entry['name']} ({serial}) disconnected", flush=True)
        for key in ("worker", "termux"):
            w = entry.get(key)
            proc = getattr(w, "proc", w)
            if proc:
                try:
                    proc.kill()
                except Exception:
                    pass
        HUB.device(entry["name"])["metrics"] = {}

    def watch(self) -> None:
        """Poll adb every 2 s: new phones join, removed phones leave."""
        while not self.stop.is_set():
            try:
                seen = {d.serial: d for d in adb.devices() if d.ready}
            except Exception:
                seen = {}
            for serial, d in seen.items():
                if serial not in self.phones:
                    try:
                        self.add_phone(d)
                    except Exception as e:
                        print(f"    could not add {serial}: {e}", flush=True)
            for serial in list(self.phones):
                if serial not in seen:
                    self.remove_phone(serial)
            self.stop.wait(2.0)

    def monitor(self) -> None:
        """Sample CPU / clocks / temperature of PC and phones every second."""
        import psutil
        psutil.cpu_percent()
        while not self.stop.is_set():
            pc = {"cpu_percent": psutil.cpu_percent()}
            with HUB.lock:
                HUB.device(PC)["metrics"] = pc
                HUB.history_metrics.append({"t": time.time(), "name": PC, "cpu": pc["cpu_percent"], "temp": None})
            for serial, e in list(self.phones.items()):
                try:
                    m = e["monitor"].sample()
                except Exception:
                    continue
                with HUB.lock:
                    HUB.device(e["name"])["metrics"] = m
                    HUB.history_metrics.append({"t": time.time(), "name": e["name"],
                                                "cpu": m["cpu_percent"], "temp": m["max_zone_c"]})
            self.stop.wait(1.0)

    def shutdown(self) -> None:
        self.stop.set()
        for serial, e in list(self.phones.items()):
            w = e.get("worker")
            if w:
                w.stop()
            try:
                adb.adb("reverse", "--remove-all", serial=serial, timeout=10)
                termux.stop_worker(serial)
            except Exception:
                pass
            if self.compute_mode:
                try:
                    adb.compute_mode_off(serial)
                except Exception:
                    pass
        if self.pc_java:
            self.pc_java.stop()
        for proc in self.pc_py or []:
            proc.kill()


# ---------------------------------------------------------------- HTTP dashboard

class Http(BaseHTTPRequestHandler):
    def log_message(self, *a) -> None:
        pass

    def _bytes(self, body: bytes, ctype: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        # local only (the server binds 127.0.0.1): lets the Watch app stop the server cleanly
        if self.path == "/api/shutdown":
            self._bytes(b"bye", "text/plain")
            threading.Thread(target=_shutdown_and_exit, daemon=True).start()
        else:
            self.send_error(404)

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/":
            self._bytes((HERE / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/history":
            with HUB.lock:
                rows = list(HUB.history_metrics)
            self._bytes(json.dumps(rows).encode(), "application/json")
        elif path == "/api/status":
            self._bytes(json.dumps(HUB.snapshot()).encode(), "application/json")
        elif path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    self.wfile.write(f"data: {json.dumps(HUB.snapshot())}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(1.0)
            except OSError:
                return
        elif path == "/pyworker.py":
            self._bytes((HERE / "pyworker.py").read_bytes(), "text/x-python; charset=utf-8")
        elif path == "/setup.sh":
            self._bytes((HERE / "termux_setup.sh").read_bytes(), "text/x-shellscript; charset=utf-8")
        else:
            self.send_error(404)


CURRENT = None  # the running Server, for /api/shutdown


def _shutdown_and_exit() -> None:
    try:
        if CURRENT:
            CURRENT.stop()
    finally:
        os._exit(0)


class Server:
    """The whole PocketCompute server, startable and stoppable from another program (the Watch app)."""

    def __init__(self, compute_mode: bool = True, screen_off: bool = False, pc_py_procs: int | None = None):
        self.compute_mode, self.screen_off = compute_mode, screen_off
        self.pc_py_procs = pc_py_procs or os.cpu_count() or 1
        self.servers: list = []
        self.dm: DeviceManager | None = None

    def start(self) -> None:
        """Raises OSError if the ports are taken (another server is already running)."""
        opened = []
        try:
            for port, handler, cls in ((WORKER_PORT, PyWorkerHandler, ThreadingTCP),
                                       (CLIENT_PORT, ClientHandler, ThreadingTCP), (HTTP_PORT, Http, ExclusiveHTTP)):
                opened.append(cls(("127.0.0.1", port), handler))
        except OSError:
            for s in opened:
                s.server_close()
            raise
        workers, clients, http = opened
        self.servers = [workers, clients, http]
        global CURRENT
        CURRENT = self
        # start the long-lived adb daemon *before* joining the kill-on-exit job, so quitting does not take it down
        try:
            adb.adb("start-server", timeout=30)
        except Exception:
            pass
        adb.kill_children_on_exit()
        for s in self.servers:
            threading.Thread(target=s.serve_forever, daemon=True).start()
        self.dm = DeviceManager(self.compute_mode, self.screen_off, self.pc_py_procs)
        self.dm.start_pc()
        threading.Thread(target=self.dm.watch, daemon=True).start()
        threading.Thread(target=self.dm.monitor, daemon=True).start()

    def stop(self) -> None:
        if self.servers:
            self.servers[0].closing = True
        if self.dm:
            self.dm.shutdown()
        for s in self.servers:
            try:
                s.shutdown()
                s.server_close()
            except Exception:
                pass


def serve(compute_mode: bool = True, screen_off: bool = False, pc_py_procs: int | None = None) -> None:
    srv = Server(compute_mode, screen_off, pc_py_procs)
    srv.start()
    print(f"PocketCompute server running. Dashboard: http://localhost:{HTTP_PORT}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("stopping...", flush=True)
    finally:
        srv.stop()
