"""Wall-clock budget indicator, not an optimizer convergence estimate."""
from contextlib import contextmanager
from threading import Event, Thread
from time import monotonic
from tqdm.auto import tqdm


@contextmanager
def solver_budget(seconds, *, enabled=True):
    if not enabled:
        yield
        return
    started = monotonic()
    stop = Event()
    bar = tqdm(total=float(seconds), desc="MILP time budget", unit="s",
               bar_format="{desc}: {bar} {n:.0f}/{total:.0f} s | elapsed {elapsed}", leave=True)
    def tick():
        while not stop.wait(1.0):
            elapsed = min(monotonic() - started, seconds)
            bar.update(max(0.0, elapsed - bar.n))
    thread = Thread(target=tick, daemon=True)
    thread.start()
    succeeded = False
    try:
        yield
        succeeded = True
    finally:
        stop.set()
        thread.join()
        elapsed = monotonic() - started
        bar.update(max(0.0, min(elapsed, seconds) - bar.n))
        if succeeded:
            # Show completion at actual elapsed time, rather than claiming the
            # entire 600-second budget was consumed if the solver ended early.
            bar.total = max(bar.n, 0.001)
            bar.set_description_str(f"MILP returned ({elapsed:.1f}s of {seconds:g}s budget)")
        else:
            bar.set_description_str("MILP interrupted")
        bar.refresh()
        bar.close()
