"""Concise, notebook-friendly diagnostics and real progress reporting."""
from contextvars import ContextVar
from contextlib import contextmanager
from functools import wraps
from time import monotonic
import builtins
import json
import os
import re
import sys
from tqdm.auto import tqdm

SHOW_TABLES=ContextVar('opensarship_show_tables',default=False)
PROGRESS=ContextVar('opensarship_progress',default=True)
COUNTED=ContextVar("opensarship_counted_progress",default=False)
COUNTED_DEPTH=ContextVar("opensarship_counted_depth",default=0)
QUIET_BAR=ContextVar("opensarship_quiet_bar",default=False)
COLOR=ContextVar('opensarship_color',default=True)
STAGE_NAMES={2:'Inventory and product identification',3:'XML audit',4:'Metadata normalization',5:'Image and metadata association',6:'Redundancy and vessel identity',7:'Compiled dataset construction',8:'Image characterization',9:'Population and taxonomy analysis',10:'Historical benchmark replay',11:'Research visualization'}

STAGE = ContextVar("opensarship_stage", default=None)


WORKERS = ContextVar("opensarship_workers", default=1)
LOOPS = ContextVar("opensarship_loops", default=None)


@contextmanager
def execution(workers):
    """Only the coordinated rebuild opts in. Keep standalone APIs serial."""
    if not 1 <= workers <= 8:
        raise ValueError("Expected 1 to 8 workers")
    token = WORKERS.set(workers)
    try:
        yield
    finally:
        WORKERS.reset(token)


def image_error(exc):
    """Keep decoder diagnostics stable when Pillow includes the input buffer's address."""
    return re.sub(r"<_?io\.BytesIO object at 0x[0-9A-Fa-f]+>", "<in-memory image>", str(exc))


def ordered_map(function, items):
    """Bound pending work and consume results in source order, including errors."""
    from collections import deque
    from concurrent.futures import ThreadPoolExecutor
    from itertools import islice
    workers = WORKERS.get()
    if workers == 1:
        yield from map(function, items)
        return
    stream = iter(items)
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="oss") as pool:
        queue = deque(pool.submit(function, item) for item in islice(stream, 2*workers))
        try:
            while queue:
                yield queue.popleft().result()
                queue.extend(pool.submit(function, item) for item in islice(stream, 1))
        finally:
            for future in queue:
                future.cancel()


class _LineProgress:
    """Send updates to the terminal owner. Redirected runs keep one completion per slow loop."""
    def __init__(self, iterable, total, desc):
        self.items = iterable
        self.total = total if total is not None else (len(iterable) if hasattr(iterable, "__len__") else None)
        self.label = (desc or "Items").removeprefix("VTOR ")
        self.details = ""

    def set_postfix(self, refresh=False, **values):
        self.details = "".join(f" | {key} {value:,}" for key,value in values.items())

    def __iter__(self):
        live = os.environ.get("OPENSARSHIP_LIVE_PROGRESS") == "1"
        started = last = monotonic()
        count = 0
        for count, item in enumerate(self.items, 1):
            yield item
            if live:
                now = monotonic()
                if now-last >= 0.5 and count != self.total:
                    self.update(count, now-started, False)
                    last = now
        elapsed = monotonic()-started
        if LOOPS.get() is not None and count and elapsed >= 1:
            LOOPS.get().append(dict(operation=self.label, items=count, seconds=round(elapsed, 3),
                                    items_per_second=round(count/elapsed, 2)))
        if live and (last != started or os.environ.get("OPENSARSHIP_STRUCTURED_PROGRESS")=="ossdd"):
            self.update(count, elapsed, True)
        elif elapsed >= 1 or os.environ.get("OPENSARSHIP_STRUCTURED_PROGRESS")=="ossdd":
            total = f"/{self.total:,}" if self.total is not None else ""
            print(f"{STAGE.get() or '[OSSDD]'} PROGRESS | {self.label} | {count:,}{total}{self.details} | {elapsed:.1f} s", flush=True)

    def update(self, count, elapsed, done):
        event = [self.label, count, self.total, self.details, round(elapsed, 2), done]
        print("@VTOR_PROGRESS", json.dumps(event), flush=True)


def counted_operation(function):
    """Use line-oriented progress throughout a Sentinel-1 run.

    Nesting is inherited by helpers, including OSSDD VTOR projection.
    Existing notebook/validation progress outside these runs is unchanged.
    """
    @wraps(function)
    def wrapped(*args, **kwargs):
        token=COUNTED.set(True)
        try:
            return function(*args, **kwargs)
        finally:
            COUNTED.reset(token)
    return wrapped


class _CountedProgress:
    """Count completed iterations, never confuse a started item with a done item."""
    interval=30.0
    slow=15.0

    def __init__(self, iterable, total, desc, report_each=False):
        self.items=iterable
        self.total=total if total is not None else (len(iterable) if hasattr(iterable,"__len__") else None)
        self.label=desc or "Items"
        self.report_each=report_each
        self.details=""

    def set_postfix(self, refresh=False, **values):
        self.details="".join(f" | {key} {value}" for key,value in values.items())

    def line(self, done, elapsed, state, depth):
        total=f"{self.total:,}" if self.total is not None else "?"
        builtins.print(f"{'  '*min(depth,2)}{self.label} | {state} | done {done:,}/{total}{self.details} | {elapsed:.1f} s",flush=True)

    def __iter__(self):
        depth=COUNTED_DEPTH.get()
        token=COUNTED_DEPTH.set(depth+1)
        started=last=monotonic();done=0;finished=False
        if self.report_each and depth==0:self.line(0,0.,"START",depth)
        try:
            for item in self.items:
                yield item
                done+=1
                now=monotonic()
                if self.report_each and depth==0:
                    self.line(done,now-started,"COMPLETE" if done==self.total else "RUNNING",depth)
                    last=now
                elif now-last>=self.interval and done!=self.total:
                    self.line(done,now-started,"RUNNING",depth);last=now
            finished=True
        finally:
            elapsed=monotonic()-started
            if not finished:
                if self.report_each or elapsed>=self.slow or last!=started:self.line(done,elapsed,"STOPPED",depth)
            elif not (self.report_each and depth==0 and done==self.total and done>0) and (self.report_each and depth==0 or elapsed>=self.slow or last!=started):
                self.line(done,elapsed,"COMPLETE" if self.total is None or done==self.total else "INCOMPLETE",depth)
            COUNTED_DEPTH.reset(token)


def _interactive_progress():
    return sys.stderr.isatty() and not os.environ.get("OPENSARSHIP_STRUCTURED_PROGRESS") and not os.environ.get("OPENSARSHIP_LIVE_PROGRESS")


class _QuietProgress:
    """Opt-in terminal bar for audited, non-logging loops; suppress nested bars."""
    def __init__(self, iterable,total,desc):
        self.items=iterable;self.total=total if total is not None else (len(iterable) if hasattr(iterable,"__len__") else None)
        self.desc=desc;self.bar=None;self.details={}

    def set_postfix(self,refresh=False,**values):
        self.details=values
        if self.bar is not None:self.bar.set_postfix(values,refresh=refresh)

    def __iter__(self):
        token=QUIET_BAR.set(True)
        try:
            with tqdm(total=self.total,desc=self.desc,unit="item",mininterval=1,delay=10,leave=True) as bar:
                self.bar=bar
                if self.details:bar.set_postfix(self.details,refresh=False)
                for item in self.items:
                    yield item
                    bar.update(1)
        finally:
            self.bar=None;QUIET_BAR.reset(token)


def progress(iterable, *, total=None, desc=None, report_each=False, quiet=False):
    # Explicit opt-in only: callers must audit the enclosing operation for
    # logging (including nested helpers). Redirected/structured output stays
    # line-oriented; only interactive clean loops use a delayed live bar.
    if QUIET_BAR.get():
        return tqdm(iterable,total=total,desc=desc,disable=True)
    if COUNTED.get() and quiet and PROGRESS.get() and _interactive_progress():
        return _QuietProgress(iterable,total,desc)
    if COUNTED.get():
        return _CountedProgress(iterable,total,desc,report_each) if PROGRESS.get() else tqdm(iterable,total=total,desc=desc,disable=True)
    if (STAGE.get() or os.environ.get("OPENSARSHIP_STRUCTURED_PROGRESS")=="ossdd") and PROGRESS.get():
        return _LineProgress(iterable, total, desc)
    return tqdm(iterable,total=total,desc=desc,unit='item',disable=not PROGRESS.get(),mininterval=1,leave=True)

def status(label, state):
    colors={'PASSED':'32','FAILED':'31','REVIEW':'33','SKIPPED':'36'}
    value=f'\x1b[{colors[state]}m{state}\x1b[0m' if COLOR.get() else state
    builtins.print(f'{label}: {value}',flush=True)

@contextmanager
def timed_operation(label, interval=30, *, heartbeat=False):
    """Report start and completion only; leave active tqdm bars uninterrupted.

    The old heartbeat arguments are accepted for compatibility but intentionally
    do not start a background logging thread.
    """
    start=monotonic()
    counted=COUNTED.get()
    if not counted:builtins.print(f'Starting: {label}',flush=True)
    try:
        yield
    except BaseException:
        message=f'{label} stopped after {monotonic()-start:.1f} s'
        if QUIET_BAR.get():tqdm.write(message,file=sys.stderr)
        else:builtins.print(message,flush=True)
        raise
    else:
        elapsed=monotonic()-start
        if not QUIET_BAR.get() and (not counted or elapsed>=_CountedProgress.slow):builtins.print(f'Completed: {label} ({elapsed:.1f} s elapsed)',flush=True)

# Existing notebook diagnostics are normalized without changing processing logic.
_NOTES={
 'Source TIFF files without JPEG counterparts':'4,027 in the reference snapshot; standalone JPEG coverage is intentionally incomplete relative to the TIFF population',
 'Source TIFF candidate coverage':'86.885% in the reference snapshot; a subset relationship, not missing mandatory source data',
 'Global cross-dataset acquisition exposure':'population overlap statistic, not a completeness measure',
 'Observations with filename class variation':'158 in the reference snapshot; known source labeling variation',
 'Previously unknown polarizations with inferred candidates':'585 in the original snapshot; 0 after standardization; inferred from single-polarization source candidates',
 'Normalized directory names':'1 in the reference snapshot; known naming variation',
 'Repaired parses':'31 in the original snapshot; 0 after physical XML repair',
 'Strict parses':'143 in the original snapshot; 174 after physical XML repair',
 'Repair events (attempted)':'known original XML defects; individual repairs are retained in audit tables',
 'Files requiring field-level review':'known metadata defects may require review even when structural checks pass',
 'Lossy character replacements (attempted)':'known original text corruption; audit retains affected fields',
 'Accepted files with lossy text repairs':'known original text corruption; inspect field audit if using affected metadata',
 'Unresolved standalone groups':'0 in the reference snapshot; nonzero requires review',
 'Unresolved standalone JPEGs':'0 in the reference snapshot; nonzero requires review',
 'Usable image files':'some native images are excluded by eligibility rules; not missing source files',
}

def log(*args,sep=' ',end='\n',flush=True,**kwargs):
    """Keep meaningful counts, suppress path samples and normalize multi-metric lines."""
    if len(args)==1 and isinstance(args[0],dict): return
    if len(args)==2 and isinstance(args[1],dict):
        builtins.print(str(args[0]),flush=True)
        for k,v in args[1].items(): log(f'{k}: {v}')
        return
    msg=sep.join(map(str,args))
    if not msg.strip(): return
    # Hide shape/debug/sample path chatter; actual exceptions still include paths.
    if re.search(r'(?i)(dataframe shape|\bdf_\w+ shape:|^\s*columns:|^\s*saved:|^\s*output:|output directory:|checkpoint saved:|export manifest saved:|^\s*exported df_|^\s*preview skipped:)',msg): return
    if re.match(r'^\s*(?:[A-Za-z]:[\\/]|/|S1[AB]_\w{8,})',msg): return
    if re.match(r'^\s*Validated CSV exports:\s*0\s*$',msg): return
    if msg.startswith('Ready for Phase '): return
    msg=re.sub(r'(?i)phases?\s+\d+\s*[–—-]\s*\d+','preceding processing steps',msg)
    msg=re.sub(r'(?i)phase\s+(\d+)',lambda m:STAGE_NAMES.get(int(m[1]),'processing step'),msg)
    # Handle semicolon / pipe-delimited metrics while leaving ordinary prose alone.
    if re.search(r'[;|]\s*[^;|:]+:',msg):
        parts=re.split(r'\s*[;|]\s*(?=[^;|:]+:)',msg)
        if len(parts)>1:
            for part in parts: log(part)
            return
    for label,note in _NOTES.items():
        if msg.strip().startswith(label+':') and 'reference snapshot' not in msg and 'known original' not in msg:
            msg+=f' ({note})'; break
    else:
        # Avoid implying that a non-100% population statistic is a missing-data error.
        if re.search(r'\d+(?:\.\d+)?%',msg) and 'gap:' not in msg.lower() and not re.search(r'\b100(?:\.0+)?%',msg):
            msg+=' (population/coverage statistic; compare with reference and structural checks)'
        elif re.search(r'(?i)\b(missing|unresolved|mismatch(?:es)?|anomalies|failures|errors)\b.*:\s*[1-9][\d,]*\s*$',msg):
            msg+=' (nonzero; review against reference snapshot and integrity checks)'
    builtins.print(msg,end=end,flush=flush,**kwargs)

def display(*objects):
    if SHOW_TABLES.get():
        from IPython.display import display as ipython_display
        ipython_display(*objects)
