import pytest
from opensarship import vqa, vqa_review
from opensarship.split_exports import digest, write_json, verify_manifest
from opensarship.pipeline import sha256_file

def test_unsplit_vqa_report_from_verified_product(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    identity={"splits":["all"],"input_mode":"enhancements","enhancement_version":"v1","input_manifest_sha256":"a"*64}
    source=tmp_path/"outputs/vqa/v0.6.0"/digest(identity);source.mkdir(parents=True)
    pq.write_table(pa.table({"split":["all","all"],"source_field":["length","length"],"provenance":["observed_source","observed_source"]}),source/"all.parquet")
    coverage={"all":{"readback_verified":True,"samples":2,"possible_samples":3,"skipped_samples":1,"selected_images":3,
        "observations_with_samples":2,"fields":{"length":{"created":2,"possible":3,"skipped":{"missing_value":1},"provenance":{"observed_source":2}}}}}
    write_json(source/"coverage.json",coverage)
    write_json(source/"manifest.json",{"schema":vqa.SCHEMA,"identity":identity,"identity_sha256":source.name,
        "counts":{"all":{"samples":2}},"files":{p.name:sha256_file(p) for p in source.iterdir()}})
    dest=vqa_review.build_vqa_review(tmp_path,source)
    verify_manifest(dest,vqa_review.SCHEMA)
    assert (dest/"sample_coverage.png").is_file() and (dest/"README.md").is_file()
    assert vqa_review.build_vqa_review(tmp_path,source)==dest
    (source/"all.parquet").write_bytes(b"corruption")
    with pytest.raises(ValueError):vqa_review.build_vqa_review(tmp_path,source)
