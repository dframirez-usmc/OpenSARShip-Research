"""Release-series routing for sanitized local validation evidence."""
import re
import subprocess
from pathlib import Path

VERSION_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\.post(?:0|[1-9][0-9]*))?")
LEGACY_SERIES = {(0, n) for n in range(14)}

def series(version):
    match = VERSION_RE.fullmatch(version) if isinstance(version, str) else None
    if not match:
        raise ValueError("Invalid software release version")
    return f"v{match[1]}.{match[2]}"

def version_at_commit(root, commit):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Invalid tested commit")
    raw = subprocess.check_output(["git", "show", f"{commit}:pyproject.toml"], cwd=Path(root), text=True, encoding="utf-8")
    project = re.search(r"(?ms)^\[project\]\s*\n(.*?)(?=^\[|\Z)", raw)
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', project[1] if project else "")
    if not match:
        raise ValueError("Cannot determine tested software version")
    series(match[1])
    return match[1]

def marker(version):
    return f"<!-- opensarship-validation-series: {series(version)} -->"

def legacy(version):
    return tuple(map(int, series(version)[1:].split("."))) in LEGACY_SERIES

def matching_issue(version, issues):
    matches = [i for i in issues if "pull_request" not in i and marker(version) in (i.get("body") or "").splitlines()]
    if len(matches) > 1:
        raise ValueError("Duplicate validation issues for release series; resolve manually")
    if not matches:
        return None
    number = matches[0]["number"]
    if type(number) is not int or number < 1:
        raise ValueError("Invalid validation issue number")
    return number
