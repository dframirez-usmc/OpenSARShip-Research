"""Research data processing for OpenSARShip, with reproducible canonical VTOR and group-stratified VQA benchmarks."""
from .pipeline import (RunConfig, run_etl, build_benchmark, load_compiled, load_master, load_research_images,
                       load_tables, load_benchmark, render_eda, show_prior_figures,
                       export_benchmark_parquet, select_samples)
from .quality import metadata_quality
__version__='0.21.10.post1'

from .preparation import prepare_dataset, split_dataset, audit_dataset, require_finalized_dataset

from .taxonomy import load_taxonomy  # legacy v0.1.0 policy reader
from .source_taxonomies import generate_vessel_taxonomy, load_vessel_taxonomy_labels, load_source_taxonomy

from .observation_reconstruction import generate_observation_reconstruction, load_observation_reconstruction, select_reconstructed_images

from .enhancements import build_enhancements

# Descriptive aliases; the underlying classification remains a taxonomy.
setup_dataset = prepare_dataset
def experimental_split(root, model, vqa_dir, **kwargs):
    """Partition an already generated unsplit VQA dataset."""
    from .dataset_model import split_vqa
    return split_vqa(root, model, vqa_dir, **kwargs)

from .vqa import runtime_example

def create_vqa_samples(root, model, **kwargs):
    """Export unsplit VQA from an exact enhanced VTOR model."""
    from .dataset_model import export_vqa
    return export_vqa(root, model, **kwargs)
from .split_exports import read_partition, latest_partition
