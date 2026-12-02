"""Pure-Python Monte Carlo estimate of pi, spread over the PC and connected phones.

    python -m pocketcompute serve      # in another terminal
    python examples/montecarlo.py
"""
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pocketcompute import PocketExecutor  # noqa: E402


def count_inside(seed: int, samples: int = 400_000) -> int:
    rnd = random.Random(seed)
    inside = 0
    for _ in range(samples):
        x, y = rnd.random(), rnd.random()
        if x * x + y * y <= 1.0:
            inside += 1
    return inside


if __name__ == "__main__":
    seeds = range(400)
    t0 = time.time()
    with PocketExecutor() as ex:
        total = sum(ex.map(count_inside, seeds))
    print(f"pi ~ {4 * total / (len(seeds) * 400_000):.6f}  in {time.time() - t0:.1f} s")
    r = ex.last_report
    print(f"tasks by device: {r['by_device']}")
    if r["saved_s"] is not None:
        print(f"phones did {r['phone_share']:.0%} of the work; PC alone would take ~{r['pc_only_est_s']} s "
              f"(saved {r['saved_s']} s)")
