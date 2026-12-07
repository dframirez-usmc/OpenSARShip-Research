"""Concise, notebook-friendly diagnostics and real progress reporting."""
from contextvars import ContextVar
from contextlib import contextmanager
from threading import Event, Thread
from time import monotonic
import builtins
import re
from tqdm.auto import tqdm

SHOW_TABLES=ContextVar('opensarship_show_tables',default=False)
PROGRESS=ContextVar('opensarship_progress',default=True)
COLOR=ContextVar('opensarship_color',default=True)
STAGE_NAMES={2:'Inventory and product identification',3:'XML audit',4:'Metadata normalization',5:'Image and metadata association',6:'Redundancy and vessel identity',7:'Compiled dataset construction',8:'Image characterization',9:'Population and taxonomy analysis',10:'Static benchmark construction',11:'Research visualization'}

def progress(iterable, *, total=None, desc=None):
    return tqdm(iterable,total=total,desc=desc,unit='item',disable=not PROGRESS.get(),mininterval=1,leave=True)

def status(label, state):
    colors={'PASSED':'32','FAILED':'31','REVIEW':'33','SKIPPED':'36'}
    value=f'\x1b[{colors[state]}m{state}\x1b[0m' if COLOR.get() else state
    builtins.print(f'{label}: {value}',flush=True)

@contextmanager
def timed_operation(label, interval=30, *, heartbeat=True):
    """Report real elapsed time, never a fabricated percent complete."""
    start=monotonic(); done=Event()
    def monitor():
        while not done.wait(interval):
            builtins.print(f'{label} still running: {(monotonic()-start)/60:.1f} min elapsed',flush=True)
    builtins.print(f'Starting: {label}',flush=True)
    worker=Thread(target=monitor,daemon=True) if heartbeat else None
    if worker: worker.start()
    try:
        yield
    except BaseException:
        builtins.print(f'{label} stopped after {monotonic()-start:.1f} s',flush=True)
        raise
    else:
        builtins.print(f'Completed: {label} ({monotonic()-start:.1f} s elapsed)',flush=True)
    finally:
        done.set()
        if worker: worker.join()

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
