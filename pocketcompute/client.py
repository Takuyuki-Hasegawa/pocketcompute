"""PocketExecutor: send work to the PocketCompute server from your own Python code.

    from pocketcompute import PocketExecutor

    def simulate(seed):          # define at module top level
        ...

    if __name__ == "__main__":   # required: workers load your file without running this block
        with PocketExecutor() as ex:
            results = list(ex.map(simulate, range(1000)))
        print(ex.last_report)    # how much the phones helped

Rules for functions sent to phones:
- defined at the top level of a .py file (not inside another function, not in a notebook)
- the file must not do heavy work at import time; put it under `if __name__ == "__main__":`
- only standard library (and numpy, if installed in Termux); no local files
- arguments and results should be small (they travel over USB)
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import hashlib
import inspect
import json
import os
import pickle
import socket
import threading
from typing import Any, Callable, Iterable, Iterator

from .server import CLIENT_PORT


class ServerNotRunning(RuntimeError):
    pass


def _function_spec(fn: Callable) -> dict:
    """Describe `fn` so a worker can rebuild it from source (works across Python versions)."""
    mod = inspect.getmodule(fn)
    path = getattr(mod, "__file__", None)
    if mod is not None and path and os.path.exists(path) and "<locals>" not in fn.__qualname__:
        src = open(path, encoding="utf-8").read()
        return {"fn": fn.__qualname__,
                "mod": {"hash": hashlib.sha1(src.encode()).hexdigest(), "src": src,
                        "name": mod.__name__, "file": os.path.basename(path),
                        "dir": os.path.dirname(os.path.abspath(path))}}
    # fallback for lambdas / notebooks: needs cloudpickle and the same Python version everywhere
    import cloudpickle
    return {"fn": None, "pkl": base64.b64encode(cloudpickle.dumps(fn)).decode()}


def _enc(args: tuple) -> str:
    return base64.b64encode(pickle.dumps(args, protocol=4)).decode()


def _dec(s: str) -> Any:
    return pickle.loads(base64.b64decode(s))


class PocketExecutor(cf.Executor):
    """Drop-in for ProcessPoolExecutor that also uses connected phones.

    where: "all" (PC + phones), "pc" or "phone".
    """

    def __init__(self, where: str = "all", host: str = "127.0.0.1", port: int = CLIENT_PORT):
        self.where, self.host, self.port = where, host, port
        self.last_report: dict | None = None
        self._closed = False

    # -- core: one job over one connection, results streamed back in any order
    def _run(self, kind: str, spec: dict, items: list) -> Iterator[tuple[int, Any]]:
        try:
            sock = socket.create_connection((self.host, self.port), timeout=5)
        except OSError:
            raise ServerNotRunning("PocketCompute server is not running. Start it with: "
                                   "python -m pocketcompute serve") from None
        sock.settimeout(None)
        f = sock.makefile("rw", encoding="utf-8", newline="\n")
        try:
            f.write(json.dumps({"op": "map", "kind": kind, "spec": spec, "items": items, "where": self.where}) + "\n")
            f.flush()
            for line in f:
                m = json.loads(line)
                if m.get("done"):
                    self.last_report = m["report"]
                    if m.get("error"):
                        raise RuntimeError(f"task failed:\n{m['error']}")
                    return
                if not m["ok"]:
                    raise RuntimeError(f"task {m['i']} failed on {m['dev']}:\n{m['err']}")
                yield m["i"], (_dec(m["val"]) if kind == "py" else m["val"])
        finally:
            sock.close()

    def _ordered(self, stream: Iterator[tuple[int, Any]], n: int) -> Iterator[Any]:
        pending: dict[int, Any] = {}
        nxt = 0
        for i, v in stream:
            pending[i] = v
            while nxt in pending:
                yield pending.pop(nxt)
                nxt += 1
        if nxt != n:
            raise RuntimeError(f"only {nxt} of {n} results arrived")

    # -- public API
    def map(self, fn: Callable, *iterables: Iterable, timeout=None, chunksize=1) -> Iterator[Any]:
        """Like Executor.map: results come back in input order."""
        items = [_enc(args) for args in zip(*iterables)]
        return self._ordered(self._run("py", _function_spec(fn), items), len(items))

    def starmap(self, fn: Callable, arg_tuples: Iterable[tuple]) -> Iterator[Any]:
        items = [_enc(tuple(a)) for a in arg_tuples]
        return self._ordered(self._run("py", _function_spec(fn), items), len(items))

    def map_builtin(self, name: str, arg_tuples: Iterable[tuple]) -> Iterator[int]:
        """Run a built-in Java task (works on phones without Termux): 'prime_count', 'mc_pi'."""
        items = [list(a) for a in arg_tuples]
        return self._ordered(self._run("java", {"name": name}, items), len(items))

    def submit(self, fn: Callable, /, *args, **kwargs) -> cf.Future:
        if kwargs:
            raise TypeError("PocketExecutor.submit does not support keyword arguments")
        fut: cf.Future = cf.Future()

        def go() -> None:
            try:
                fut.set_result(next(iter(self.map(fn, *[[a] for a in args]))))
            except BaseException as e:
                fut.set_exception(e)

        threading.Thread(target=go, daemon=True).start()
        return fut

    def status(self) -> dict:
        with socket.create_connection((self.host, self.port), timeout=5) as s:
            f = s.makefile("rw", encoding="utf-8", newline="\n")
            f.write('{"op": "status"}\n')
            f.flush()
            return json.loads(f.readline())

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._closed = True
