"""Sentinel-1 product identifier parsing from the vetted Phase 2 code."""
import re
import pandas as pd

# Sentinel-1 product identifier pattern
SENTINEL1_PATTERN = re.compile(
    r"^"
    r"(?P<satellite>S1[A-Z])_"
    r"(?P<acquisition_mode>[A-Z0-9]{2})_"
    r"(?P<product_code>GRD[HMF]|SLC_)_"
    r"(?P<processing_level>\d)"
    r"(?P<product_class>[A-Z])"
    r"(?P<polarization_code>DV|DH|SV|SH)_"
    r"(?P<start_time>\d{8}T\d{6})_"
    r"(?P<stop_time>\d{8}T\d{6})_"
    r"(?P<absolute_orbit>\d{6})_"
    r"(?P<data_take_id>[0-9A-F]{6})_"
    r"(?P<product_uid>[0-9A-F]{4})"
    r"$"
)

# Expected polarization membership, not TIFF band order
POLARIZATION_MAP = {
    "DV": ("VV", "VH"),
    "DH": ("HH", "HV"),
    "SV": ("VV",),
    "SH": ("HH",),
}

PRODUCT_TYPE_MAP = {
    "GRDH": "GRD",
    "GRDM": "GRD",
    "GRDF": "GRD",
    "SLC_": "SLC",
}

PRODUCT_RESOLUTION_MAP = {
    "GRDH": "High",
    "GRDM": "Medium",
    "GRDF": "Full",
    "SLC_": None,
}

ACQUISITION_MODE_MAP = {
    "IW": "Interferometric Wide Swath",
    "EW": "Extra Wide Swath",
    "SM": "Stripmap",
    "WV": "Wave",
}

PRODUCT_CLASS_MAP = {
    "S": "Standard",
    "A": "Annotation",
}

# Original notebook cell 31
def parse_sentinel1_product(scene_directory_name):
    """
    Decompose a Sentinel-1 product directory name.

    Preserve the original directory name and generate a
    normalized Sentinel-1 product identifier.
    """

    scene_directory_name = str(scene_directory_name)

    # Remove extraneous directory suffix, if present
    scene_id = re.sub(
        r"_\(\d+\)$",
        "",
        scene_directory_name,
    )

    result = {
        "scene_directory_name": scene_directory_name,
        "scene_id": scene_id,
        "scene_name_normalized": (
            scene_directory_name != scene_id
        ),
        "scene_parse_success": False,
    }

    # Match the normalized product identifier
    match = SENTINEL1_PATTERN.fullmatch(scene_id)

    if match is None:
        return result

    fields = match.groupdict()

    # Preserve all original decomposed attributes
    result.update(fields)

    # Interpret product attributes
    result["product_type"] = PRODUCT_TYPE_MAP.get(
        fields["product_code"]
    )

    result["product_resolution"] = PRODUCT_RESOLUTION_MAP.get(
        fields["product_code"]
    )

    result["acquisition_mode_description"] = ACQUISITION_MODE_MAP.get(
        fields["acquisition_mode"]
    )

    result["product_class_description"] = PRODUCT_CLASS_MAP.get(
        fields["product_class"]
    )

    # Expected polarization configuration
    polarizations = POLARIZATION_MAP.get(
        fields["polarization_code"],
        (),
    )

    result["expected_polarizations"] = polarizations

    result["expected_polarization_count"] = len(
        polarizations
    )

    # Convert acquisition timestamps
    result["acquisition_start_utc"] = pd.to_datetime(
        fields["start_time"],
        format="%Y%m%dT%H%M%S",
        utc=True,
        errors="coerce",
    )

    result["acquisition_stop_utc"] = pd.to_datetime(
        fields["stop_time"],
        format="%Y%m%dT%H%M%S",
        utc=True,
        errors="coerce",
    )

    result["acquisition_duration_sec"] = (
        result["acquisition_stop_utc"]
        - result["acquisition_start_utc"]
    ).total_seconds()

    # Additional numerical representations
    result["absolute_orbit_int"] = int(
        fields["absolute_orbit"]
    )

    result["data_take_id_int"] = int(
        fields["data_take_id"],
        16,
    )

    result["scene_parse_success"] = True

    return result

