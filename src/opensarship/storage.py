"""Lossless, non-executable, column-oriented JSON/gzip checkpoint storage.

One gzip stream, one JSON record per table. No Python object deserialization.
Use read_checkpoint for restoration of pandas dtypes and tuple-valued fields.
"""
from __future__ import annotations
import base64
import gzip
import json
import math
import os
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
import numpy as np
import pandas as pd

FORMAT = 'opensarship-column-json-v1'

def _encode(v):
    if v is pd.NA: return {'$':'NA'}
    if v is pd.NaT: return {'$':'NaT'}
    if v is None or isinstance(v, (str, bool, int)): return v
    if isinstance(v, np.generic):
        if isinstance(v, np.datetime64): return {'$':'npdatetime','v':str(v),'dtype':str(v.dtype)}
        if isinstance(v, np.timedelta64): return {'$':'nptimedelta','v':int(v.astype('int64')),'dtype':str(v.dtype)}
        return _encode(v.item())
    if isinstance(v, float):
        return v if math.isfinite(v) else {'$':'float','v':str(v)}
    if isinstance(v, pd.Timestamp): return {'$':'timestamp','v':v.isoformat(),'tz':str(v.tz) if v.tz is not None else None}
    if isinstance(v, pd.Timedelta): return {'$':'timedelta','v':v.value}
    if isinstance(v, pd.Interval): return {'$':'interval','l':_encode(v.left),'r':_encode(v.right),'closed':v.closed}
    if isinstance(v, datetime): return {'$':'datetime','v':v.isoformat()}
    if isinstance(v, date): return {'$':'date','v':v.isoformat()}
    if isinstance(v, timedelta): return {'$':'pytimedelta','v':[v.days,v.seconds,v.microseconds]}
    if isinstance(v, Decimal): return {'$':'decimal','v':str(v)}
    if isinstance(v, complex): return {'$':'complex','v':[_encode(v.real),_encode(v.imag)]}
    if isinstance(v, bytes): return {'$':'bytes','v':base64.b64encode(v).decode('ascii')}
    if isinstance(v, Path): return {'$':'path','v':str(v)}
    if isinstance(v, tuple): return {'$':'tuple','v':[_encode(x) for x in v]}
    if isinstance(v, list): return [_encode(x) for x in v]
    if isinstance(v, (set,frozenset)): return {'$':'set' if isinstance(v,set) else 'frozenset','v':[_encode(x) for x in sorted(v,key=repr)]}
    if isinstance(v, dict): return {'$':'dict','v':[[_encode(k),_encode(x)] for k,x in v.items()]}
    if isinstance(v, np.ndarray): return {'$':'array','dtype':str(v.dtype),'v':_encode(v.tolist())}
    raise TypeError(f'Unsupported checkpoint value: {type(v).__name__}; add an explicit codec')

def _decode(v):
    if isinstance(v,list): return [_decode(x) for x in v]
    if not isinstance(v,dict): return v
    t=v['$']; x=v.get('v')
    if t=='NA': return pd.NA
    if t=='NaT': return pd.NaT
    if t=='float': return float(x)
    if t=='timestamp':
        a=pd.Timestamp(x); return a.tz_convert(v['tz']) if v['tz'] else a
    if t=='timedelta': return pd.Timedelta(x,unit='ns')
    if t=='interval': return pd.Interval(_decode(v['l']),_decode(v['r']),closed=v['closed'])
    if t=='datetime': return datetime.fromisoformat(x)
    if t=='date': return date.fromisoformat(x)
    if t=='pytimedelta': return timedelta(days=x[0],seconds=x[1],microseconds=x[2])
    if t=='decimal': return Decimal(x)
    if t=='complex': return complex(*map(_decode,x))
    if t=='bytes': return base64.b64decode(x)
    if t=='path': return Path(x)
    if t=='tuple': return tuple(map(_decode,x))
    if t=='set': return set(map(_decode,x))
    if t=='frozenset': return frozenset(map(_decode,x))
    if t=='dict': return {_decode(k):_decode(y) for k,y in x}
    if t=='array': return np.asarray(_decode(x),dtype=v['dtype'])
    if t=='npdatetime': return np.asarray(x,dtype=v['dtype'])[()]
    if t=='nptimedelta': return np.asarray(x,dtype='int64').astype(v['dtype'])[()]
    raise ValueError(f'Unknown checkpoint value tag: {t}')

def _vector(a):
    dtype=a.dtype
    if isinstance(dtype,pd.CategoricalDtype):
        cat=pd.Categorical(a)
        return {'dtype':'category','categories':_axis(cat.categories),'ordered':cat.ordered,'codes':cat.codes.tolist()}
    return {'dtype':str(dtype),'values':[_encode(x) for x in a.tolist()]}

def _unvector(s):
    if s['dtype']=='category': return pd.Categorical.from_codes(s['codes'],categories=_unaxis(s['categories']),ordered=s['ordered'])
    return pd.Series([_decode(x) for x in s['values']],dtype=s['dtype']).array

def _axis(a):
    if isinstance(a,pd.RangeIndex): return {'kind':'range','start':a.start,'stop':a.stop,'step':a.step,'name':_encode(a.name)}
    if isinstance(a,pd.MultiIndex): return {'kind':'multi','levels':[_axis(l) for l in a.levels],'codes':[c.tolist() for c in a.codes],'names':_encode(list(a.names))}
    return {'kind':'index','name':_encode(a.name),'vector':_vector(a),'freq':getattr(a,'freqstr',None)}

def _unaxis(a):
    if a['kind']=='range': return pd.RangeIndex(a['start'],a['stop'],a['step'],name=_decode(a['name']))
    if a['kind']=='multi': return pd.MultiIndex(levels=[_unaxis(l) for l in a['levels']],codes=a['codes'],names=_decode(a['names']))
    v=_unvector(a['vector']); idx=pd.Index(v,name=_decode(a['name']),tupleize_cols=False)
    if a.get('freq') and isinstance(idx,(pd.DatetimeIndex,pd.TimedeltaIndex)): idx.freq=a['freq']
    return idx

def pack_frame(frame):
    return {'index':_axis(frame.index),'columns':_axis(frame.columns),'data':[_vector(frame.iloc[:,i]) for i in range(frame.shape[1])]}

def unpack_frame(payload):
    index=_unaxis(payload['index']); cols=_unaxis(payload['columns'])
    out=pd.DataFrame({i:_unvector(v) for i,v in enumerate(payload['data'])},index=index)
    out.columns=cols
    return out

def _dump(obj): return json.dumps(obj,ensure_ascii=False,allow_nan=False,separators=(',',':'))

def write_checkpoint(checkpoint, path, compression='gzip'):
    """Atomically replace a gzip JSON checkpoint; preserve original pandas values."""
    if compression!='gzip': raise ValueError('Only gzip is supported')
    from .runtime import progress, log
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    log("Writing typed checkpoint")
    fd,tmp=tempfile.mkstemp(prefix=path.name+'.',dir=path.parent); os.close(fd)
    try:
        tables={k:v for k,v in checkpoint.items() if k in ('dataframes','reports')}
        meta={k:v for k,v in checkpoint.items() if k not in tables}
        with open(tmp,'wb') as raw, gzip.GzipFile(filename='',mode='wb',fileobj=raw,mtime=0) as z:
            def line(obj): z.write((_dump(obj)+'\n').encode('utf-8'))
            line({'format':FORMAT,'metadata':_encode(meta),'tables':{k:list(v) for k,v in tables.items()}})
            records=((category,name,frame) for category,frames in tables.items() for name,frame in frames.items())
            for category,name,frame in progress(records,total=sum(map(len,tables.values())),desc='Serializing checkpoint tables'):
                line({'category':category,'name':name,'frame':pack_frame(frame)})
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def read_checkpoint(path, compression='gzip', *, names=None):
    """Load and verify table inventory; optionally return only named tables."""
    if compression!='gzip': raise ValueError('Only gzip is supported')
    wanted=None if names is None else set(names)
    with gzip.open(path,'rt',encoding='utf-8') as stream:
        head=json.loads(next(stream))
        if head.get('format')!=FORMAT: raise ValueError(f'Unsupported checkpoint: {path}')
        result=_decode(head['metadata']); expected={(k,n) for k,ns in head['tables'].items() for n in ns}; seen=set()
        for k in head['tables']: result[k]={}
        for line in stream:
            obj=json.loads(line); key=(obj['category'],obj['name'])
            if key not in expected or key in seen: raise ValueError(f'Invalid table record {key}')
            seen.add(key)
            if wanted is None or key[1] in wanted: result[key[0]][key[1]]=unpack_frame(obj['frame'])
        if seen!=expected: raise ValueError('Incomplete checkpoint')
        if wanted is not None and not wanted<={n for _,n in seen}: raise KeyError(wanted-{n for _,n in seen})
        return result

def export_parquet(frame, path):
    """Optional analysis export. JSON-encode mixed object columns, not scalar numeric columns.

    The checkpoint remains authoritative for exact Python collection types.
    """
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    out=frame.copy(); encoded=[]
    for c in out.select_dtypes(include='object').columns:
        if not all(isinstance(v,str) or v is None or v is pd.NA or isinstance(v,float) and math.isnan(v) for v in out[c]):
            out[c]=out[c].map(lambda v:_dump(_encode(v))); encoded.append(str(c))
    out.to_parquet(path,engine='pyarrow',index=True)
    path.with_suffix('.schema.json').write_text(json.dumps({'tagged_json_columns':encoded},indent=2),encoding='utf-8')
    return path
