"""PocketCompute command line.

  python -m pocketcompute devices            list connected phones
  python -m pocketcompute info               device details (SoC, cores, clocks, memory)
  python -m pocketcompute monitor            live CPU usage / clocks / temperature
  python -m pocketcompute bench              PC only vs phone only vs PC + phone
  python -m pocketcompute serve              keep devices connected, run jobs, dashboard on :8765
  python -m pocketcompute watch              small desktop window; starts and stops the server with it
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from . import adb
from .scheduler import Task, run
from .workers import AndroidWorker, LocalWorker, Worker


def ready_devices(serial: str | None) -> list[adb.Device]:
    devs = adb.devices()
    for d in devs:
        if d.state == "unauthorized":
            print(f"! {d.serial}: tap 'Allow USB debugging' on the phone", file=sys.stderr)
    devs = [d for d in devs if d.ready and (serial is None or d.serial == serial)]
    return devs


def cmd_devices(a) -> None:
    devs = adb.devices()
    if not devs:
        print("No device. Connect a phone with USB debugging enabled.")
    for d in devs:
        print(f"{d.serial:24} {d.state:14} {d.model}")


def cmd_info(a) -> None:
    for d in ready_devices(a.serial):
        print(json.dumps({"serial": d.serial, **adb.info(d.serial)}, ensure_ascii=False, indent=2))


def cmd_monitor(a) -> None:
    import psutil
    devs = ready_devices(a.serial)
    mons = [adb.PhoneMonitor(d.serial) for d in devs]
    psutil.cpu_percent()
    for m in mons:
        m.sample()
    try:
        while True:
            time.sleep(a.interval)
            parts = [f"PC {psutil.cpu_percent():5.1f}%"]
            for d, m in zip(devs, mons):
                s = m.sample()
                mhz = max(s["mhz"]) if s["mhz"] else 0
                parts.append(f"{d.model or d.serial} {s['cpu_percent']:5.1f}% max {mhz}MHz "
                             f"zone {s['max_zone_c']}C batt {s['battery_c']}C")
            print(" | ".join(parts), flush=True)
    except KeyboardInterrupt:
        pass


def make_tasks(task: str, n: int, chunks: int) -> list[Task]:
    if task == "mc_pi":
        # n random points split into equal chunks, each with its own seed
        per = -(-n // chunks)
        return [Task(i, "mc_pi", (per, i + 1)) for i in range(chunks)]
    step = -(-n // chunks)
    ranges = [(lo, min(lo + step, n)) for lo in range(0, n, step)]
    # biggest numbers are the slowest chunks: hand them out first so no slow chunk is left for the end
    ranges.reverse()
    return [Task(i, "prime_count", r) for i, r in enumerate(ranges)]


def bench_once(label: str, workers: list[Worker], tasks: list[Task], monitors) -> dict:
    for m in monitors:
        m.sample()
    r = run(tasks, workers)
    total = sum(r.results.values())
    after = [m.sample() for m in monitors]
    row = {
        "mode": label, "wall_s": round(r.wall_s, 2), "result": total,
        "per_worker": {k: {"tasks": v.tasks, "busy_s": round(v.busy_s, 1),
                           "overhead_s": round(v.roundtrip_s - v.busy_s, 2)} for k, v in r.stats.items()},
        "phone_after": after,
    }
    split = ", ".join(f"{k} {v.tasks}" for k, v in r.stats.items())
    print(f"{label:12} {r.wall_s:7.2f} s   tasks: {split}   result={total}", flush=True)
    return row


def cmd_bench(a) -> None:
    devs = ready_devices(a.serial)
    tasks = make_tasks(a.task, a.n, a.chunks)
    pc = LocalWorker(threads=a.pc_threads)
    phones: list[AndroidWorker] = []
    try:
        for d in devs:
            label = d.model or d.serial
            phones.append(AndroidWorker(d.serial, label=label, threads=a.phone_threads))
        what = f"count primes below {a.n:,}" if a.task == "prime_count" else f"Monte Carlo pi with {a.n:,} points"
        print(f"task: {what} in {len(tasks)} chunks")
        print(f"PC: {pc.cores} slots" + "".join(f" | {p.name}: {p.cores} slots" for p in phones))
        mons = [adb.PhoneMonitor(p.serial) for p in phones]
        rows = [bench_once("PC only", [pc], tasks, mons)]
        if phones:
            rows.append(bench_once("phone only", list(phones), tasks, mons))
            rows.append(bench_once("PC + phone", [pc, *phones], tasks, mons))
            base, both = rows[0]["wall_s"], rows[2]["wall_s"]
            print(f"\nspeedup PC+phone vs PC only: x{base / both:.3f}  ({(base - both) / base * 100:+.1f}% time saved)")
        else:
            print("(no phone connected: only the PC was measured)")
        if a.save:
            out = Path(a.save)
            out.mkdir(parents=True, exist_ok=True)
            f = out / f"bench_{datetime.now():%Y%m%d_%H%M%S}.json"
            meta = {"task": a.task, "n": a.n, "chunks": a.chunks, "phones": [adb.info(p.serial) for p in phones]}
            f.write_text(json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"saved {f}")
    finally:
        for w in [pc, *phones]:
            w.stop()


def cmd_serve(a) -> None:
    from .server import serve
    serve(compute_mode=not a.no_compute_mode, screen_off=a.screen_off, pc_py_procs=a.pc_procs)


def cmd_watch(a) -> None:
    from .watch import main as watch_main
    watch_main([sys.argv[0]])


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="pocketcompute")
    p.add_argument("-s", "--serial", help="use only this device")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("devices").set_defaults(fn=cmd_devices)
    sub.add_parser("info").set_defaults(fn=cmd_info)
    m = sub.add_parser("monitor")
    m.add_argument("--interval", type=float, default=1.0)
    m.set_defaults(fn=cmd_monitor)
    b = sub.add_parser("bench")
    b.add_argument("--task", choices=["prime_count", "mc_pi"], default="prime_count",
                   help="prime_count: integer division heavy; mc_pi: multiply/float heavy")
    b.add_argument("--n", type=int, default=30_000_000, help="prime_count: primes below n; mc_pi: number of points")
    b.add_argument("--chunks", type=int, default=600)
    b.add_argument("--pc-threads", type=int, help="default: all PC cores")
    b.add_argument("--phone-threads", type=int, help="default: all phone cores")
    b.add_argument("--save", default="benchmarks/results", help="folder for JSON results ('' to skip)")
    b.set_defaults(fn=cmd_bench)
    sv = sub.add_parser("serve")
    sv.add_argument("--no-compute-mode", action="store_true", help="leave phone settings untouched")
    sv.add_argument("--screen-off", action="store_true", help="turn the phone screen off while computing")
    sv.add_argument("--pc-procs", type=int, help="Python worker processes on the PC (default: all cores)")
    sv.set_defaults(fn=cmd_serve)
    sub.add_parser("watch").set_defaults(fn=cmd_watch)
    a = p.parse_args(argv)
    try:
        a.fn(a)
    except adb.AdbError as e:
        sys.exit(f"adb: {e}")


if __name__ == "__main__":
    main()
