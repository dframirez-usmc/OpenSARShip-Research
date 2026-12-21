"""Seeded group-stratified partitioning of a completed unsplit VQA dataset.

No MILP, objective function, test-quality ranking, question regeneration, or
per-image randomization. All leakage edges are closed before selecting groups.
"""
from collections import Counter, defaultdict
from pathlib import Path
import random
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq, vqa
from .pipeline import sha256_file
from .split_exports import digest, membership_digest, require, verify_manifest, write_json, read_json

SCHEMA = "opensarship-vqa-stratified-split-v1"
VERSION = "v0.20.0"
POLICY = "seeded_multilabel_group_stratification_v1"
GROUP_KINDS = frozenset(("canonical_observation_id","vessel_candidate_group_id","split_group_vessel_id"))
FIELDS = tuple(vqa.CLASSIFICATION_FIELDS)


class Groups:
    """Use all canonical IDs, including omitted intermediary observations."""
    def __init__(self, ids):
        ids=list(ids)
        require(ids and len(ids)==len(set(ids)) and all(isinstance(k,str) and k for k in ids),
                "Invalid canonical target population")
        self.parent={k:k for k in ids}

    def find(self,k):
        require(k in self.parent,"Unknown leakage endpoint: "+str(k))
        while self.parent[k]!=k:
            self.parent[k]=self.parent[self.parent[k]]
            k=self.parent[k]
        return k

    def union(self,a,b):
        a,b=self.find(a),self.find(b)
        if a!=b:
            # Deterministic survivor makes ordering of witnesses irrelevant.
            lo,hi=sorted((a,b));self.parent[hi]=lo

    def witnesses(self,rows,key,member):
        seen={}
        for row in rows:
            k=key(row);v=member(row)
            require(k is not None,"Missing protected group identity")
            self.find(v)
            if k in seen:self.union(v,seen[k])
            else:seen[k]=v


def assign_groups(component, labels, *, seed=42, test_fraction=.2):
    """Random rare-class-first coverage, then proportional-size filling.

    Never put the final independent group for any emitted class in TEST.
    An exact count and all-class TEST coverage can be impossible; report both
    rather than breaking protection or searching an optimization space.
    """
    require(type(seed) is int and 0<test_fraction<1,"Invalid split seed/fraction")
    require(component and set(labels)<=set(component),"Invalid split population")
    members=defaultdict(set); group_labels=defaultdict(set); class_groups=defaultdict(set)
    counts=defaultdict(Counter); totals=Counter()
    for oid,g in component.items():
        members[g].add(oid)
        for label in labels.get(oid,set()):
            group_labels[g].add(label);class_groups[label].add(g)
            counts[g][label]+=1;totals[label]+=1
    require(len(members)>=2,"Fewer than two independent leakage components")
    rng=random.Random(seed)
    order=sorted(members);rng.shuffle(order)
    rank={g:i for i,g in enumerate(order)}
    train_remaining={k:len(v) for k,v in class_groups.items()}
    test=set();test_counts=Counter();test_size=0
    target=max(1,min(len(component)-1,round(test_fraction*len(component))))
    def can_add(g):
        return (g not in test and len(test)<len(members)-1 and
                all(train_remaining[k]>1 for k in group_labels[g]))
    def add(g):
        nonlocal test_size
        test.add(g);test_size+=len(members[g]);test_counts.update(counts[g])
        for k in group_labels[g]:train_remaining[k]-=1
    # Rare classes receive priority, using a stable seed-shuffled ordering,
    # not metadata quality or an optimized score.
    for label in sorted(class_groups,key=lambda k:(len(class_groups[k]),k)):
        if test_counts[label] or len(class_groups[label])<2:continue
        for g in sorted(class_groups[label],key=rank.get):
            if can_add(g):
                add(g);break
    # Seek roughly proportional class support, then fill remaining capacity
    # in the same seeded random order. Groups are always indivisible.
    for proportional in (True,False):
        for g in order:
            if test_size>=target:break
            if not can_add(g):continue
            if proportional and group_labels[g] and not any(
                    test_counts[k]<test_fraction*totals[k] for k in group_labels[g]):
                continue
            # Prefer under-target size unless the next group is closer or
            # no TEST group has yet been selected.
            if test and abs(target-test_size-len(members[g]))>abs(target-test_size):continue
            add(g)
    require(test and len(test)<len(members),"No valid nonempty test partition without leakage or lost TRAIN classes")
    assignment={oid:("test" if g in test else "train") for oid,g in component.items()}
    coverage=[]
    for field,label in sorted(totals):
        key=(field,label);total=totals[key];nt=test_counts[key]
        require(total-nt>0,"A class disappeared from TRAIN")
        coverage.append(dict(source_field=field,label=label,observations=total,train=total-nt,test=nt,
                             independent_groups=len(class_groups[key]),
                             status="both" if nt else "single_protected_group" if len(class_groups[key])==1
                             else "train_only_group_constraint"))
    return assignment,dict(target_test_observations=target,actual_test_observations=test_size,
                           requested_test_fraction=test_fraction,actual_test_fraction=test_size/len(component),
                           groups=len(members),train_groups=len(members)-len(test),test_groups=len(test),
                           largest_group=max(map(len,members.values())),classes=coverage)


def scan_samples(source,groups):
    """Close every emitted-image hash and donor link and count labels by target."""
    labels=defaultdict(set); sample_ids=set(); observations=set(); image_owner={}; hashes={}
    input_path=source/"all.parquet"
    for batch in pq.ParquetFile(input_path).iter_batches(batch_size=4096,columns=[
            "sample_id","observation_id","split","source_field","short_label","donor_observation_ids","image"]):
        for row in batch.to_pylist():
            oid=row["observation_id"]; sid=row["sample_id"]
            require(row["split"]=="all" and sid and sid not in sample_ids,"Invalid or duplicate unsplit sample")
            groups.find(oid);observations.add(oid);sample_ids.add(sid)
            im=row["image"]; iid=im["image_id"];sha=im["sha256"]
            require(iid and sha and image_owner.setdefault(iid,oid)==oid,"VQA image ownership differs")
            groups.union(oid,hashes.setdefault(sha,oid))
            for donor in row["donor_observation_ids"]:
                groups.union(oid,donor)
            if row["source_field"] in FIELDS:
                require(isinstance(row["short_label"],str) and row["short_label"],"Invalid classification label")
                labels[oid].add((row["source_field"],row["short_label"]))
    require(sample_ids,"Unsplit VQA output contains no samples")
    return observations,labels,sample_ids


def partition_rows(source,stage,assignment,expected_ids):
    """Partition existing rows exactly; only the split field may change."""
    file=pq.ParquetFile(source/"all.parquet");schema=file.schema_arrow
    split_index=schema.get_field_index("split")
    counts=Counter();seen=set()
    with pq.ParquetWriter(stage/"train.parquet",schema,compression="zstd") as train, \
         pq.ParquetWriter(stage/"test.parquet",schema,compression="zstd") as test:
        for batch in file.iter_batches(batch_size=4096):
            table=pa.Table.from_batches([batch]);obs=table["observation_id"].to_pylist()
            for name,writer in (("train",train),("test",test)):
                mask=pa.array([assignment[k]==name for k in obs])
                subset=table.filter(mask)
                if not subset.num_rows:continue
                ids=subset["sample_id"].to_pylist()
                require(len(set(ids))==len(ids) and not seen.intersection(ids),"Duplicate partitioned sample")
                seen.update(ids);counts[name]+=len(ids)
                subset=subset.set_column(split_index,schema.field(split_index),pa.array([name]*len(ids),type=pa.string()))
                writer.write_table(subset)
    require(seen==expected_ids and counts["train"] and counts["test"],"VQA row conservation failed")
    # Independently reconcile full row values in original order, not merely hashes/IDs.
    import pyarrow.compute as pc
    for name in ("train","test"):
        def chunks():
            for batch in file.iter_batches(batch_size=4096):
                table=pa.Table.from_batches([batch]);mask=pa.array([assignment[k]==name for k in table["observation_id"].to_pylist()])
                table=table.filter(mask)
                if table.num_rows:
                    yield table.set_column(split_index,schema.field(split_index),pa.array([name]*table.num_rows,type=pa.string()))
        rows=pq.ParquetFile(stage/(name+".parquet"))
        require(rows.metadata.num_rows==counts[name],"Partition readback count differs")
        # Streaming compare across different row-group boundaries.
        left=iter(chunks());right=(pa.Table.from_batches([b]) for b in rows.iter_batches(batch_size=4096))
        a=next(left,None);b=next(right,None)
        while a is not None and b is not None:
            n=min(len(a),len(b))
            require(a.slice(0,n).equals(b.slice(0,n)),"Partition row readback differs")
            a=a.slice(n) if n<len(a) else next(left,None)
            b=b.slice(n) if n<len(b) else next(right,None)
        require(a is None and b is None,"Partition readback length differs")
    return dict(counts)


def build(root,canonical,enhanced,vqa_dir,*,seed=42,test_fraction=.2):
    """Create immutable TRAIN/TEST outputs from one exact unsplit VQA artifact."""
    from . import vtor_canonical as vc, vtor_build as vb
    root=Path(root).resolve();canonical=acq.filesystem_path(canonical);enhanced=acq.filesystem_path(enhanced);vqa_dir=acq.filesystem_path(vqa_dir)
    cm=vc.verify(canonical);index,paths=vb.components(root,enhanced)
    source=verify_manifest(vqa_dir,vqa.SCHEMA)
    require(source["identity"]["input_mode"]=="enhancements" and source["identity"]["splits"]==["all"]
            and set(source["counts"])=={"all"} and source["identity"]["input_manifest_sha256"]==
            sha256_file(paths["measurements"]/"manifest.json"),"Expected an unsplit VQA export from this enhanced snapshot")
    ids=pq.read_table(canonical/"observations.parquet",columns=["observation_id"])["observation_id"].to_pylist()
    enhanced_ids=pq.read_table(paths["structural"]/"observations.parquet",columns=["observation_id"])["observation_id"].to_pylist()
    require(set(ids)==set(enhanced_ids),"Canonical and enhanced target populations differ")
    groups=Groups(ids)
    members=pq.read_table(canonical/"group_members.parquet").to_pylist()
    groups.witnesses((r for r in members if r["group_kind"] in GROUP_KINDS),
                     lambda r:(r["group_kind"],r["group_id"]),lambda r:r["observation_id"])
    for r in pq.read_table(canonical/"constraint_edges.parquet",filters=[("constraint_type","=","exact_content")]).to_pylist():
        groups.union(r["observation_id_a"],r["observation_id_b"])
    # Shared strong-identifier component proposals are a conservative leakage
    # guard, not an accepted merge of real vessels.
    components={r["vessel_id"]:r["component_id"] for r in pq.read_table(paths["graph"]/"component_members.parquet").to_pylist()}
    targets=pq.read_table(canonical/"observations.parquet",columns=["observation_id","vessel_candidate_id"]).to_pylist()
    groups.witnesses(targets,lambda r:components[r["vessel_candidate_id"]],lambda r:r["observation_id"])
    observations,labels,sample_ids=scan_samples(vqa_dir,groups)
    require(len(sample_ids)==source["counts"]["all"]["samples"],"Unsplit sample population differs")
    component={oid:groups.find(oid) for oid in sorted(observations)}
    assignment,report=assign_groups(component,labels,seed=seed,test_fraction=test_fraction)
    require(len({(component[k],assignment[k]) for k in assignment})==len(set(component.values())),
            "Protected component crosses partitions")
    identity=dict(schema=SCHEMA,version=VERSION,policy=POLICY,seed=seed,test_fraction=test_fraction,
                  acquisition_disjoint=False,canonical_manifest=sha256_file(canonical/"manifest.json"),
                  enhanced_manifest=sha256_file(enhanced/"manifest.json"),vqa_manifest=sha256_file(vqa_dir/"manifest.json"),
                  generator=sha256_file(Path(__file__)),source_membership=membership_digest(observations),
                  test_membership=membership_digest(k for k in assignment if assignment[k]=="test"),
                  train_membership=membership_digest(k for k in assignment if assignment[k]=="train"))
    parent=acq.filesystem_path(root/"outputs/experimental_split"/VERSION)
    parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if dest.exists():
        m=verify_manifest(dest,SCHEMA);require(m["identity"]==identity,"Frozen stratified split differs")
        return dest
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        counts=partition_rows(vqa_dir,stage,assignment,sample_ids)
        records=[dict(observation_id=k,component_id=component[k],split=assignment[k]) for k in sorted(assignment)]
        pq.write_table(pa.Table.from_pylist(records),stage/"assignments.parquet",compression="zstd")
        require(pq.read_table(stage/"assignments.parquet").to_pylist()==records,"Assignment readback differs")
        report.update(samples=counts,observations=len(assignment),protected_groups=sorted(GROUP_KINDS),
                      leakage_violations=0,acquisition_disjoint=False,
                      note="Class support counts observations; classes blocked by indivisible groups remain TRAIN-only.")
        write_json(stage/"coverage.json",report)
        write_json(stage/"split_lock.json",dict(identity=identity,train_observation_ids=sorted(k for k in assignment if assignment[k]=="train"),
                   test_observation_ids=sorted(k for k in assignment if assignment[k]=="test")))
        write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=identity,identity_sha256=dest.name,
                   counts={s:dict(samples=counts[s],observations=sum(x==s for x in assignment.values())) for s in counts},
                   files={p.name:sha256_file(p) for p in stage.iterdir()}))
        verify_manifest(stage,SCHEMA);acq.publish_directory(stage,dest)
    return dest
