"""Pull-based scheduler: every worker slot takes the next task as soon as it is free.

Faster devices simply take more tasks, so PC/phone speed differences balance out
without any tuning.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

from .workers import Worker


@dataclass
class Task:
    id: int
    name: str
    args: tuple

    def line(self) -> str:
        return " ".join(["TASK", str(self.id), self.name, *map(str, self.args)])


@dataclass
class WorkerStats:
    tasks: int = 0
    busy_s: float = 0.0          # compute time reported by the worker
    roundtrip_s: float = 0.0     # time seen by the host (includes transfer)


@dataclass
class RunResult:
    results: dict[int, int]
    wall_s: float
    stats: dict[str, WorkerStats] = field(default_factory=dict)


def run(tasks: list[Task], workers: list[Worker], on_done=None) -> RunResult:
    q: queue.Queue[Task] = queue.Queue()
    for t in tasks:
        q.put(t)
    results: dict[int, int] = {}
    stats = {w.name: WorkerStats() for w in workers}
    lock = threading.Lock()
    errors: list[BaseException] = []

    def slot(w: Worker) -> None:
        conn = w.connect()
        try:
            while not errors:
                try:
                    t = q.get_nowait()
                except queue.Empty:
                    return
                t0 = time.perf_counter()
                reply = conn.request(t.line()).split()
                rt = time.perf_counter() - t0
                if reply[0] != "DONE":
                    raise RuntimeError(f"{w.name}: {' '.join(reply)}")
                with lock:
                    results[t.id] = int(reply[2])
                    s = stats[w.name]
                    s.tasks += 1
                    s.busy_s += int(reply[3]) / 1e6
                    s.roundtrip_s += rt
                if on_done:
                    on_done(w.name, t)
        except BaseException as e:  # surface the first failure to the caller
            errors.append(e)
        finally:
            conn.close()

    threads = [threading.Thread(target=slot, args=(w,), daemon=True)
               for w in workers for _ in range(w.cores)]
    start = time.perf_counter()
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    wall = time.perf_counter() - start
    if errors:
        raise errors[0]
    return RunResult(results, wall, stats)
