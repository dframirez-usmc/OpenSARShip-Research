"""v0.20 end-to-end pipeline: source -> canonical VTOR -> overlays -> VQA -> split."""
from pathlib import Path
import tempfile

import pyarrow.parquet as pq

from . import acquisition as acq, preparation, vtor_build as vb, vtor_canonical as vc, vqa
from .pipeline import sha256_file
from .split_exports import digest, require, verify_manifest, write_json, read_json
from .runtime import WORKERS

SCHEMA = "opensarship-dataset-model-v1"
MODES = ("canonical","enhanced")


def manifest_hash(path):
    return sha256_file(Path(path)/"manifest.json")


def verify_overlay(canonical,paths):
    """Overlay cannot change canonical keys, source identities or original bytes."""
    def compare(name,columns,filters=None):
        base=pq.read_table(canonical/(name+".parquet"),columns=columns)
        other=pq.read_table(paths["structural"]/(name+".parquet"),columns=columns,filters=filters)
        require(base.sort_by([(columns[0],"ascending")]).equals(other.sort_by([(columns[0],"ascending")])),
                "Enhanced overlay changes canonical "+name)
    compare("observations",["observation_id","xml_record_id","scene_id","vessel_candidate_id","time_candidate_id",
                             "data_take_group_id","accepted_vessel_id","accepted_time_id"])
    compare("rasters",["raster_id","observation_id","native_image_id","relative_path","sha256","width_px","height_px","channel_count"],
            [("kind","=","native")])
    compare("source_records",["xml_record_id","observation_id","source_sha256","parsed_sha256","raw_fields_json","normalization_json"])
    compare("source_products",["scene_id","data_take_group_id","product_type","metadata_json"])


def publish(root,canonical,enhanced=None):
    """A model binds independently immutable canonical and optional enhanced layers."""
    root=acq.filesystem_path(Path(root).resolve())
    mode="enhanced" if enhanced else "canonical"
    components={}
    for name,path in (("canonical",canonical),("enhanced",enhanced)):
        if path:
            path=acq.filesystem_path(path)
            components[name]=dict(path=path.relative_to(root).as_posix(),sha256=manifest_hash(path))
    identity=dict(schema=SCHEMA,mode=mode,components=components,generator=sha256_file(Path(__file__)))
    parent=root/"enhancements/vtor/models"/mode
    parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name;stage.mkdir()
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=identity,identity_sha256=dest.name,files={}))
            verify_manifest(stage,SCHEMA);acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    return dest


def open_model(root,directory):
    """Open exactly one versioned model, never select a snapshot by mtime."""
    root=acq.filesystem_path(Path(root).resolve());directory=acq.filesystem_path(Path(directory).resolve())
    require(directory.is_relative_to(root/"enhancements/vtor/models"),"Model outside workspace")
    identity=verify_manifest(directory,SCHEMA)["identity"]
    mode=identity["mode"]
    require(mode in MODES and set(identity["components"])==({"canonical","enhanced"} if mode=="enhanced" else {"canonical"}),
            "Invalid model component inventory")
    paths={}
    for name,row in identity["components"].items():
        path=root/vb.vtor.safe_relative(row["path"])
        # Relative paths point only to the expected artifact family.
        family=root/"enhancements/vtor"/("canonical" if name=="canonical" else "snapshots")
        require(path.resolve().is_relative_to(family.resolve()) and not path.is_symlink() and
                manifest_hash(path)==row["sha256"],"Model component differs: "+name)
        paths[name]=path
    vc.verify(paths["canonical"])
    if mode=="enhanced":
        _,layers=vb.components(root,paths["enhanced"])
        verify_overlay(paths["canonical"],layers)
    return mode,paths


class Catalog:
    """Explicit canonical and enhanced namespaces in a single verified model."""
    def __init__(self,root,directory):
        mode,paths=open_model(root,directory)
        self.mode=mode;self.directory=Path(directory);self.paths=paths
        self.canonical=vc.Catalog(root,paths["canonical"])
        self.enhanced=None
        if mode=="enhanced":
            from .vtor_queries import Catalog as EnhancedCatalog
            self.enhanced=EnhancedCatalog.from_snapshot(paths["enhanced"])

    def read(self,relation,*,columns=None,filters=None):
        layer,sep,name=relation.partition(".")
        require(sep and name,"Use canonical.<relation> or enhanced.<layer>.<relation>")
        if layer=="canonical":
            return self.canonical.read(name,columns=columns,filters=filters)
        require(layer=="enhanced" and self.enhanced is not None,"Enhanced data is not present in canonical mode")
        return self.enhanced.read(name,columns=columns,filters=filters)

    def graph(self,*,mode="canonical",node_types=None):
        require(mode in MODES,"Unknown graph mode")
        if mode=="canonical":
            return self.canonical.graph(node_types=node_types)
        require(self.enhanced is not None,"Enhanced graph is unavailable")
        # Enhanced topology references the existing structural nodes; include
        # canonical source-file nodes and links, which never acquire omissions.
        graph=self.canonical.graph(node_types=node_types)
        other=self.enhanced.graph(node_types=node_types)
        graph.add_nodes_from(other.nodes(data=True))
        graph.add_edges_from(other.edges(keys=True,data=True))
        return graph


def export_vqa(root,model,**kwargs):
    mode,paths=open_model(root,model)
    require(mode=="enhanced","VQA requires scientific enhancement/omission decisions")
    _,layers=vb.components(root,paths["enhanced"])
    return vqa.create_vqa_samples(root,layers["measurements"],splits=("all",),**kwargs)


def split_vqa(root,model,vqa_dir,*,seed=42,test_fraction=.2):
    mode,paths=open_model(root,model)
    require(mode=="enhanced","Experimental splitting requires an enhanced model and unsplit VQA")
    from .stratified_split import build
    return build(root,paths["canonical"],paths["enhanced"],Path(vqa_dir),seed=seed,test_fraction=test_fraction)


def run(root,*,mode="enhanced",catalog_only=False,skip_split=False,seed=42,test_fraction=.2,
        workers=4,enhancement_version="unsplit_v1"):
    require(mode in MODES and type(workers) is int and 1<=workers<=8 and type(seed) is int and
            0<test_fraction<1,"Invalid pipeline options")
    root=Path(root).resolve()
    stages=vb.Stages();token=WORKERS.set(workers)
    try:
        with preparation.canonical_preparation(root,stages) as (cfg,source,prep_mode):
            with stages("Canonical ETL into VTOR graph"):
                canonical=vc.build(root,cfg,source)
                cm=vc.verify(canonical)
                canonical_model=publish(root,canonical)
            enhanced=None
            if mode=="enhanced":
                # The canonical model is published first; its path and hash
                # are never modified by an enhancement builder.
                enhanced=vb.build(root,enhancement_version,stages=stages)
                with stages("Verify independent canonical and enhanced layers"):
                    index,layers=vb.components(root,enhanced)
                    verify_overlay(canonical,layers)
            model=publish(root,canonical,enhanced) if enhanced else canonical_model
        # Recheck source outside the scoped preparation context. Nothing in
        # VQA or split writes dataset/; perform the required final check last.
        metrics=dict(canonical_files_verified=cm["counts"]["source_files"],
                     observations=cm["counts"]["observations"],native_images=cm["counts"]["rasters"],
                     canonical_relations=len(cm["counts"]),xml_documents=cm["counts"]["xml_documents"])
        digests=dict(canonical=manifest_hash(canonical),model=manifest_hash(model))
        local=dict(mode=mode,preparation=prep_mode,model=acq.ordinary_path(model),
                   canonical=acq.ordinary_path(canonical),canonical_model=acq.ordinary_path(canonical_model),canonical_counts=cm["counts"],
                   stage_seconds=stages.seconds)
        if enhanced:
            digests["enhanced"]=manifest_hash(enhanced)
            local["enhanced"]=acq.ordinary_path(enhanced)
            metrics.update(enhanced_relations=len(index["relations"]),processing_targets=index["cohort"]["targets"],
                           processing_images=index["cohort"]["images"])
        if enhanced and not catalog_only:
            with stages("Multitask unsplit VQA dataset generation"):
                vqa_dir=vqa.create_vqa_samples(root,layers["measurements"],splits=("all",))
                vm=verify_manifest(vqa_dir,vqa.SCHEMA)
                require(set(vm["counts"])=={"all"},"Expected unsplit VQA")
                metrics["vqa_samples"]=vm["counts"]["all"]["samples"]
                metrics["vqa_skipped"]=vm["counts"]["all"]["skipped_samples"]
                digests["vqa"]=manifest_hash(vqa_dir);local["vqa"]=acq.ordinary_path(vqa_dir)
            if not skip_split:
                with stages("Randomized group-stratified benchmark construction"):
                    from .stratified_split import build,SCHEMA as SPLIT_SCHEMA
                    split=build(root,canonical,enhanced,vqa_dir,seed=seed,test_fraction=test_fraction)
                    sm=verify_manifest(split,SPLIT_SCHEMA)
                    require(sum(x["samples"] for x in sm["counts"].values())==metrics["vqa_samples"],
                            "Split sample population differs from unsplit VQA")
                    local["split"]=acq.ordinary_path(split);local["split_coverage"]=read_json(split/"coverage.json")
                    digests["split"]=manifest_hash(split)
                    for s,v in sm["counts"].items():
                        metrics[s+"_samples"]=v["samples"];metrics[s+"_observations"]=v["observations"]
        with stages("Independent canonical integrity verification"):
            final_cfg,final=preparation.require_finalized_dataset(root,return_scientific_audit=True)
            require(final_cfg.output_root==cfg.output_root and final["approved_reference_status"]=="PASSED" and
                    all(final[k]["sha256"]==source[k]["sha256"] for k in vc.SOURCE_FINGERPRINTS),
                    "Golden dataset or scientific reference changed during pipeline")
            require(manifest_hash(canonical)==digests["canonical"],"Canonical catalog changed during enhancements")
            digests.update({k:source[k]["sha256"] for k in vc.SOURCE_FINGERPRINTS})
        local["stage_seconds"]=stages.seconds
        return dict(metrics=metrics,digests=digests,local=local)
    finally:
        WORKERS.reset(token)
