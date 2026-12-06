import numpy as np
import pandas as pd
import pytest
from opensarship.storage import read_checkpoint, write_checkpoint

def test_roundtrip_mixed_types(tmp_path):
    df=pd.DataFrame({'object':pd.Series([('VV','VH'),None,pd.NA,np.nan],dtype=object),
        'text':pd.Series(['001',None,'a','b'],dtype='string'),
        'nullable':pd.Series([1,None,3,4],dtype='Int64'),
        'float':[.1,np.inf,np.nan,-0.0],
        'flag':pd.Series([True,False,None,True],dtype='boolean'),
        'cat':pd.Categorical(['a','b',None,'a'],categories=['a','b','c'],ordered=True),
        'utc':pd.to_datetime(['2020-01-01',None,'2020-01-02','2020-01-03'],utc=True)})
    df.index=pd.MultiIndex.from_tuples([('a',1),('a',2),('b',1),('b',2)],names=['group','index'])
    path=tmp_path/'test.json.gz'
    write_checkpoint({'phase':2,'dataframes':{'a':df,'empty':df.iloc[:0]},'reports':{'x':df}},path)
    restored=read_checkpoint(path)
    pd.testing.assert_frame_equal(restored['dataframes']['a'],df,check_exact=True)
    pd.testing.assert_frame_equal(restored['dataframes']['empty'],df.iloc[:0],check_exact=True)
    pd.testing.assert_frame_equal(restored['reports']['x'],df,check_exact=True)
    assert list(read_checkpoint(path,names=['a'])['dataframes'])==['a']
    with pytest.raises(KeyError): read_checkpoint(path,names=['missing'])

def test_object_collection_and_column_index(tmp_path):
    f=pd.DataFrame([[{'key':('01',None)},[1,2]], [frozenset({'VV','VH'}),b'bytes']],dtype=object)
    f.columns=pd.MultiIndex.from_tuples([('A','x'),('B','y')],names=['top','bottom'])
    path=tmp_path/'test.json.gz'; write_checkpoint({'dataframes':{'f':f}},path)
    pd.testing.assert_frame_equal(f,read_checkpoint(path)['dataframes']['f'],check_exact=True)

def test_corrupt_checkpoint_rejected(tmp_path):
    p=tmp_path/'bad.json.gz'; p.write_bytes(b'not gzip')
    with pytest.raises(OSError): read_checkpoint(p)
