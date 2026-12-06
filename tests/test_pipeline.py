import json
import pandas as pd
import pytest
from opensarship import RunConfig, select_samples

def test_config_source_paths(tmp_path):
    data=tmp_path/'data'; out=tmp_path/'outputs'; cfg=RunConfig(data,out)
    with pytest.raises(FileNotFoundError): cfg.verify_sources()
    for p in cfg.dataset_paths.values(): p.mkdir(parents=True)
    cfg.verify_sources()
    assert cfg.checkpoint(2).name=='opensarship_inventory.json.gz'
    with pytest.raises(ValueError): RunConfig(data,data/'OpenSARShip-1'/'outputs')

def test_sample_selection():
    observations=pd.DataFrame({'observation_id':['a','b','c'],'split':['train','test','train'],'eligible_ais_length':[True,True,False],'ais_length_m':[100.,200.,None]})
    images=pd.DataFrame({'observation_id':['a','a','b','c'],'split':['train','train','test','train'],'image_id':['i1','i2','i3','i4'],'filepath':['a','b','c','d'],'relative_path':['a','b','c','d'],'source_dataset':['x']*4,'product_type':['GRD']*4,'resolved_polarization':['VV','VH','VV','VV'],'flag_image_usable':[True]*4,'image_representation':['Patch_Uint8']*4})
    manifest=pd.DataFrame({'task':['ais_length'],'target_fields_json':[json.dumps(['ais_length_m'])],'eligibility_field':['eligible_ais_length']})
    t={'df_experimental_observations':observations,'df_experimental_images':images,'df_experiment_task_manifest':manifest}
    assert select_samples(t,split='train',task='ais_length').image_id.tolist()==['i1']
    assert select_samples(t,split='test',task='ais_length').ais_length_m.tolist()==[200.]
