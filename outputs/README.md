# Final research outputs

Generated, immutable TRAIN/TEST and task-specific products. `experimental_split/` contains typed exports, manifests and exact frozen membership locks. `vqa/` contains task samples and accounting. Generated data remain local and ignored; review and approve each manifest before declaring a golden benchmark.

Unsplit VQA has an `all.parquet` file and no TEST lock or assignment. Split VQA has independent `train.parquet` and `test.parquet` files. The identity records the input mode and corresponding version. Developmental outputs can be removed by explicit downstream cleanup; only an approved major release confers golden status.
