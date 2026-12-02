![PocketCompute — use your phone's CPU from your PC](docs/hero.png)

# PocketCompute

**Turn unused smartphones into extra computing power.**
Your PC doesn't have to work alone.

PocketCompute turns an old Android smartphone into an additional computing node for your PC.
Plug it in over USB, and the PC hands suitable tasks to the phone, collects the results, and shows how much the phone actually helped.

> **Status: early experiment.** Built and tested on **one setup only**:
> a Windows 11 laptop (AMD Ryzen 5 5500U) and a **Xiaomi Redmi Note 9S** (Snapdragon 720G, Android 12, MIUI 14).
> Other Android phones will probably work (nothing here is specific to Xiaomi except the install notes),
> but they have not been tried. Reports for other devices are very welcome.

## Supported devices

| Device | Status |
|---|---|
| Xiaomi Redmi Note 9S (Snapdragon 720G, Android 12) | **Tested**: built-in tasks, Python functions via Termux, Watch app |
| Other Android phones (arm64, Android 7+) | Untested. Should work in principle; please open an issue with your results |
| Host PC | Tested on Windows 11 only. The Watch app and process cleanup use Windows APIs; the server and CLI are plain Python |

## What it is good for (and what not)

PocketCompute speeds up **computations you run yourself and can split into independent pieces**:
simulations, parameter sweeps, Monte Carlo, batch number crunching, from your own Python code.

It does **not** make everyday PC use faster. A video that stutters in the browser, too many tabs, a slow app:
that work lives inside a running program on the PC, which cannot be moved to a phone (different CPU architecture,
separate memory, and USB is far too slow to send video frames back). For those, check memory use and
hardware video decoding first.

---

## Quick start

Requirements on the PC: Windows (for the Watch app; the rest also runs elsewhere), Python 3.10+, a JDK
(`java`, `javac`), Android SDK platform-tools (`adb`) and build-tools (`d8`, only for building the worker).

```bash
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt   # psutil, PySide6
.venv\Scripts\python scripts/build_worker.py              # build the worker for PC and Android
```

Then double-click **`start.vbs`** (or run `python -m pocketcompute watch`). This opens **PocketCompute Watch**,
a small desktop window. Opening it starts the server; quitting it stops the server.

![PocketCompute Watch](docs/watch.png)

- Plug in a phone and it joins within 2 seconds. Unplug it and its unfinished tasks go back to the PC.
- The window shows CPU use of the PC and the phone, phone temperature and clock,
  **how much of the work the phones did**, and **the time saved** compared with the PC alone.
- **Charts** opens the full dashboard (CPU and temperature over the last two minutes, recent jobs) in its own window.
- Right-click: pin on top, send to back, 日本語 / English, six color themes.

![Charts window](docs/charts.png)

On the phone: nothing to install for built-in tasks. Enable USB debugging (see below).
To run **your own Python functions** on the phone too, install Termux once (see *Python on the phone*).

### Use it from your Python code

```python
from pocketcompute import PocketExecutor

def simulate(seed):                 # top level of a .py file
    ...

if __name__ == "__main__":          # required: workers load this file without running this block
    with PocketExecutor() as ex:    # instead of ProcessPoolExecutor
        results = list(ex.map(simulate, range(1000)))
    print(ex.last_report)           # tasks per device, phone share, estimated time saved
```

`PocketExecutor(where="pc" | "phone" | "all")` limits where tasks run. `ex.map_builtin("mc_pi", args)` runs a
built-in Java task, which works on phones without Termux. See `examples/montecarlo.py`.

Rules for functions sent to phones: define them at the top level of a file; use only the standard library
(and numpy if it is installed in Termux); keep arguments and results small; put heavy work only under
`if __name__ == "__main__":`.

### Command line

```bash
python -m pocketcompute devices       # is the phone visible?
python -m pocketcompute info          # SoC, cores, clocks, memory
python -m pocketcompute monitor       # live CPU usage / clock / temperature of PC and phone
python -m pocketcompute bench         # PC only vs phone only vs PC + phone (built-in tasks)
python -m pocketcompute serve         # the server alone, dashboard at http://localhost:8765
python -m pocketcompute watch         # the desktop window (starts and stops the server)
```

### Python on the phone (Termux)

Install the **GitHub build** of Termux (`termux-app_*_arm64-v8a.apk` from
https://github.com/termux/termux-app/releases) and open it once. PocketCompute does the rest:
the GitHub build is debuggable, so the PC can run commands inside Termux with `adb shell run-as com.termux`.
Python and numpy are installed that way, and from then on the server copies `pyworker.py` into Termux and
starts it every time the phone is plugged in. Nothing needs to be typed on the phone.

With the F-Droid or Play builds (not debuggable), run `curl -fsSL http://127.0.0.1:8765/setup.sh | sh`
inside Termux while the server is running instead.

Functions travel as **source code** (the file that defines them, cached by hash), not as pickled bytecode,
so the PC and the phone may run different Python versions (tested: PC 3.12, phone 3.14).

On Xiaomi phones `adb install` may fail with `INSTALL_FAILED_VERIFICATION_FAILURE` until
**Install via USB** is turned on in Developer options.

`bench` counts primes below 30,000,000 in 600 independent chunks, runs it three ways, prints the wall time, how many chunks each device took and the speedup, and saves a JSON file under `benchmarks/results/`.

### Enable USB debugging on the phone

1. Settings → About phone → tap **MIUI version** (or **Build number**) 7 times to unlock Developer options.
2. Settings → Additional settings → Developer options → turn on **USB debugging**.
   On Xiaomi phones also turn on **USB debugging (Security settings)** if shown.
3. Connect the USB cable, choose **File transfer** mode, and tap **Allow** on the "Allow USB debugging?" dialog (tick "Always allow from this computer").
4. `python -m pocketcompute devices` should now list the phone as `device`.

---

## How it works

```
             YOUR PC                                   ANDROID PHONE
 ┌──────────────────────────────┐   USB / ADB   ┌──────────────────────────────┐
 │ your code / pocketcompute CLI│               │ app_process (no app install) │
 │  └ scheduler (pull queue)    │ ─ adb forward ─▶  └ Worker.java  :27183       │
 │  └ LocalWorker (same Java)   │   TCP over USB│     one thread per connection│
 │  └ monitor (psutil, /proc)   │ ◀─ adb shell ──   /proc/stat, cpufreq, temps │
 └──────────────────────────────┘               └──────────────────────────────┘
```

### 1. Running code on the phone without installing an app

The worker is a small Java program. `scripts/build_worker.py` compiles it twice:

- as normal `.class` files for the PC's JVM, and
- as a `classes.dex` jar (with Android's `d8`) for the phone.

The host pushes the jar to `/data/local/tmp` and starts it with Android's built-in `app_process`
(the same trick [scrcpy](https://github.com/Genymobile/scrcpy) uses):

```
adb push worker-android.jar /data/local/tmp/pocketcompute-worker.jar
adb shell CLASSPATH=/data/local/tmp/pocketcompute-worker.jar app_process /system/bin dev.pocketcompute.Worker 27183
adb forward tcp:0 tcp:27183
```

The worker lives only as long as that `adb shell` session: unplugging the cable stops it. Nothing stays on the phone except one small file in `/data/local/tmp`.

We considered three ways to get code onto the phone:

| Approach | How | Pros | Cons |
|---|---|---|---|
| **A. adb push + app_process** (current) | Push a dex/jar or a native aarch64 binary, run it from `adb shell` | No install on the phone. Closest to "plug & compute" | Tasks must be written in Java/Kotlin or compiled code, not Python |
| B. Termux + `adb reverse` | Run a Python worker inside Termux | Arbitrary Python functions | One-time setup on the phone; aggressive battery savers (MIUI) may kill it |
| C. Dedicated Android app | Foreground service in Kotlin | Most polished | Most work; later phase |

Plan: keep A as the zero-setup path, add B for running arbitrary Python (Phase 2), consider C later.

### 2. Protocol

Plain text, one line per message, over TCP (localhost on each side, carried over USB by `adb forward`):

```
HELLO                         -> HELLO <cores> <vm>
TASK <id> <name> <args...>    -> DONE <id> <result> <micros> | ERR <id> <message>
EXIT                          -> worker exits
```

Each connection runs one task at a time. The host opens as many connections as the device has cores.

### 3. Scheduling: pull, not push

Every worker slot takes the next task from a shared queue the moment it is free.
A fast PC simply takes more chunks than a slow phone, so no speed ratio needs to be configured.
The slowest chunks (largest numbers) are handed out first so that no long chunk is left running at the end.

### 4. Keeping things clean

- The server runs in its own process. The Watch window and the charts window are separate processes too,
  so a busy window never stalls the work.
- On Windows every child process (Java worker, Python workers, adb sessions) is placed in a job object that is
  killed when the server exits, even on a crash.
- Workers started by the server exit as soon as the server goes away. A phone worker that keeps retrying through
  `adb reverse` while nothing listens on the PC can hang the adb daemon, so this matters.
- While a phone is plugged in, *compute mode* keeps it awake on USB power and stops cached background apps
  (`svc power stayon usb`, `am kill-all`; no root needed). `serve --screen-off` also turns the screen off.

### 5. Fair comparison

The PC runs the **same Java worker** as the phone (`LocalWorker`), so "PC only" vs "PC + phone" compares identical code, not Python vs Java.

### 6. Measurement

| What | Where it comes from |
|---|---|
| PC CPU usage | `psutil` |
| Phone CPU usage | `/proc/stat` deltas via `adb shell` |
| Phone clocks | `/sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq` |
| Phone temperature | `/sys/class/thermal/thermal_zone*/temp`, `dumpsys battery` |
| Compute vs transfer | worker-reported compute time vs host round-trip time per task |

Speedup is defined as `time(PC only) / time(PC + phone)`.
The live "time saved" estimate assumes the PC alone would have needed `wall x total_tasks / pc_tasks`.
Checked against real PC-only runs, it was within a few percent for Java tasks and about 8 % too high for
Python tasks (the PC slows down a little while it also feeds the phone).
We also record transfer overhead and how clocks drop when the phone heats up over long runs.

### First results (2026-12-02)

PC: AMD Ryzen 5 5500U laptop (6 cores / 12 threads, 15 W). Phone: Redmi Note 9S (Snapdragon 720G, Android 12). Same Java code on both.

| Workload | PC only | Phone only | PC + phone | Time saved | Chunks PC / phone |
|---|---|---|---|---|---|
| `prime_count` below 30M (64-bit integer division) | 4.84 s | 3.93 s | 2.21 s | **54 %** | 284 / 316 |
| `mc_pi` 2 billion points (multiply / floating point) | 2.27 s | 3.67 s | 1.79 s | **21 %** | 437 / 163 |

- The phone beat the laptop on `prime_count`. Trial division is dominated by 64-bit integer division, which is much cheaper on the Cortex-A76 than on Zen 2. Results depend heavily on the kind of arithmetic.
- On the more typical `mc_pi`, the phone adds about a fifth to the PC's throughput.
- Transfer overhead was small (about 2 s of round-trip time summed over ~300 tasks on 8 slots).
- These runs last only a few seconds. Long runs (thermal throttling) are not measured yet.

### Python functions on the phone (2026-12-02)

Pure-Python Monte Carlo (400 tasks, `examples/montecarlo.py`):

| PC only | Phone only | PC + phone | Time saved | Tasks PC / phone |
|---|---|---|---|---|
| 10.9 s | 22.7 s | 8.5 s | **22 %** | 287 / 113 |

### What to expect

The Snapdragon 720G has 2 × Cortex-A76 (2.3 GHz) + 6 × Cortex-A55 (1.8 GHz).
Its multi-core throughput is roughly 10–20 % of a current desktop CPU, so one phone will not double your PC's speed.
The point of the project is to measure honestly how much an unused device can add.

Good workloads: small input, heavy compute, independent chunks — Monte Carlo, parameter sweeps, hashing, prime search.
Poor workloads: anything that ships a lot of data (e.g. batches of images); many phones only have USB 2.0, and transfer time quickly dominates.

---

## Project layout

```
pocketcompute/      host side (Python)
  server.py         server: devices, job queue, dashboard and APIs
  client.py         PocketExecutor
  pyworker.py       Python worker (PC and Termux; one file, standard library only)
  termux.py         drives Termux from the PC (run-as)
  watch.py          PocketCompute Watch (desktop window) and the charts window
  dashboard.html    charts page
  adb.py, workers.py, scheduler.py, __main__.py
  _worker/          build output of the Java worker (not committed)
examples/           montecarlo.py
docs/               screenshots
start.vbs           starts the Watch without a console window
worker/src/         Java worker (runs on PC JVM and on Android via app_process)
scripts/            build_worker.py
benchmarks/results/ JSON results of `bench`
```

## Roadmap

**Phase 1 — Device connection**
- [x] USB communication through ADB
- [x] Detect Android devices from the PC
- [x] Read device information
- [x] Measure CPU usage, clocks and temperature
- [x] Run a computation on Android (no app install)

**Phase 2 — Distributed computing**
- [x] Task protocol and pull-based scheduler
- [x] Run PC and phone in parallel
- [x] Python API shaped like `concurrent.futures` (`PocketExecutor().map(f, items)`)
- [x] Python worker on Termux for arbitrary functions (started from the PC, no typing on the phone)

**Phase 3 — Dashboard**
- [x] Desktop window (PocketCompute Watch) and charts window (CPU, temperature, task split, time saved)
- [ ] Thermal throttling over long runs
- [ ] Start with Windows, tray-only mode

**Phase 4 — Ecosystem**
- [ ] Multiple phones
- [ ] GPU (OpenCL / Vulkan compute) experiments
- [ ] Tablets, old laptops, Raspberry Pi

## What this project is not

It does not merge CPU cores across devices into one machine, and it does not replace GPUs or servers.
It distributes independent tasks to devices that would otherwise sit unused in a drawer.

## License

MIT — use it, copy it, change it, sell it. No permission needed.
