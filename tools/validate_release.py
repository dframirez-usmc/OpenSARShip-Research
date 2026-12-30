"""Human-authorized local validation; fixed commands, live terminal, local receipts."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import platform
import queue
import re
import shlex
import subprocess
import sys
import threading
import time
import traceback
import uuid
import xml.etree.ElementTree as ET

from validation_evidence import read_json, write_json
from release_series import version_at_commit, series

ROOT = Path(__file__).resolve().parents[1]
from validation_profiles import VTOR_PROFILES, ENHANCEMENT_CHECKS, LOCAL_ONLY, PROFILES, PROFILE_ALIASES, canonical_profile, operations


STATUS_COLORS = {"PASSED": "1;32", "FAILED": "1;31", "RUNNING": "36",
                 "SKIPPED": "33", "BLOCKED": "1;33", "CANCELLED": "33", "PENDING": "90", "REVIEW": "33", "PROGRESS": "36"}


def color_enabled(mode="auto", stream=None):
    """Honor explicit selection; auto uses only a color-capable terminal."""
    if mode == "always":
        return True
    if mode == "never":
        return False
    stream = sys.stdout if stream is None else stream
    return ("NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb"
            and getattr(stream, "isatty", lambda: False)())


def status_text(state, mode="auto", stream=None):
    """Format a status for display only; never store it in report data."""
    if state in STATUS_COLORS and color_enabled(mode, stream):
        return f"\x1b[{STATUS_COLORS[state]}m{state}\x1b[0m"
    return state


def utc():
    return datetime.now(timezone.utc).isoformat()


def git(*args, root=ROOT):
    return subprocess.check_output(["git", *args], cwd=root, text=True, encoding="utf-8",
                                   errors="replace", shell=False).strip()


def checkout(root=ROOT):
    sha = git("rev-parse", "HEAD", root=root)
    branch = git("rev-parse", "--abbrev-ref", "HEAD", root=root)
    dirty = git("status", "--porcelain", "--untracked-files=normal", root=root)
    try:
        origin = git("remote", "get-url", "origin", root=root).lower().removesuffix(".git").rstrip("/")
    except subprocess.CalledProcessError:
        origin = ""
    accepted = ("https://github.com/dframirez-usmc/opensarship-research",
                "git@github.com:dframirez-usmc/opensarship-research",
                "ssh://git@github.com/dframirez-usmc/opensarship-research")
    return sha, branch, dirty, origin in accepted


def command_text(argv):
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def make_plan(profile, run, *, explicit=None, allow_new=False, verify_reuse=False, split_version="v1",
              enhancement_version="v1", canonical_only=False, repeat=False, release=False, workers=None,
              mode="enhanced", catalog_only=False, skip_split=False, seed=42, test_fraction=.2, compare_receipt=None,
              ossdd_catalog=None, ossdd_base_model=None, verify_ossdd_source=False,
              ossdd_component=None, ossdd_max_patches=None, ossdd_cdse_snapshot=None,
              ossdd_geometry=None, ossdd_association=None, ossdd_metadata=None, ossdd_review=None, ossdd_candidates=None,
              sentinel1_scene_plan=None, sentinel1_selection=None):
    """No command is read from remote metadata or evaluated as a shell string."""
    profile = canonical_profile(profile)
    ops = operations(profile)
    if (repeat or release) and profile != "vtor-rebuild":
        raise ValueError("--repeat and --release require vtor-rebuild")
    if workers is not None and profile not in ("vtor-rebuild","dataset-pipeline"):
        raise ValueError("--workers requires a dataset rebuild")
    if workers is not None and workers not in range(1, 9):
        raise ValueError("Expected 1 to 8 workers")
    if canonical_only and "setup" not in ops:
        raise ValueError("Canonical-only mode requires a setup operation")
    py = [sys.executable, "-u"]
    def step(name, args, evidence=None):
        return {"name": name, "argv": py + args, "evidence": str(evidence) if evidence else None}
    def collect(name, kind, extra=()):
        # The builder passes evidence to the runner for a single durable JSON receipt.
        dest = run / (f".{kind}.pending" if kind in VTOR_PROFILES else name + ".json")
        return step(name, ["tools/validation_evidence.py", kind, "--output", str(dest), *extra], dest)
    plan = []
    # Every validation profile starts with software checks.
    plan += [step("pip-check", ["-m", "pip", "check"]),
                 step("pytest", ["-m", "pytest", "-q", "--junitxml", str(run / "pytest.xml")]),
                 step("compile", ["-m", "compileall", "-q", "src", "scripts", "tools", "reports/generate_reports.py","reports/review_ossdd.py","reports/review_ossdd_candidates.py","reports/finalize_ossdd.py"])]
    if profile != "sentinel1-acquisition" and (sentinel1_scene_plan is not None or sentinel1_selection is not None):
        raise ValueError("Sentinel-1 options require sentinel1-acquisition")
    if profile == "sentinel1-acquisition":
        if sentinel1_scene_plan is None or sentinel1_selection not in (None,"first","pilot"):
            raise ValueError("sentinel1-acquisition requires exact --sentinel1-scene-plan and valid selection")
        if any(x is not None for x in (ossdd_catalog,ossdd_base_model,ossdd_component,ossdd_max_patches,ossdd_cdse_snapshot,
                                         ossdd_geometry,ossdd_association,ossdd_metadata,ossdd_review,ossdd_candidates)) or verify_ossdd_source:
            raise ValueError("Sentinel-1 profile does not accept OSSDD options")
        dest=run/"sentinel1-acquisition.json"
        plan.append(step("sentinel1-acquisition",["scripts/acquire_sentinel1.py","--offline","--scene-plan",str(sentinel1_scene_plan),
                         "--selection",sentinel1_selection or "first","--output",str(dest)],dest))
        return plan
    review_inputs=(ossdd_geometry,ossdd_association,ossdd_metadata)
    if profile!="ossdd-review" and any(x is not None for x in review_inputs):
        raise ValueError("OSSDD review artifacts require ossdd-review")
    if profile!="ossdd-candidates" and ossdd_review is not None:
        raise ValueError("--ossdd-review requires ossdd-candidates")
    if profile!="ossdd-final" and ossdd_candidates is not None:
        raise ValueError("--ossdd-candidates requires ossdd-final")
    if profile=="ossdd-final":
        if (ossdd_candidates is None or any(x is not None for x in (ossdd_component,ossdd_base_model,ossdd_catalog,
                ossdd_max_patches,ossdd_cdse_snapshot,ossdd_review,*review_inputs)) or verify_ossdd_source):
            raise ValueError("ossdd-final requires exact --ossdd-candidates only")
        dest=run/"ossdd-final.json"
        plan.append(step("ossdd-final",["reports/finalize_ossdd.py","--candidates",str(ossdd_candidates),
                    "--output",str(dest)],dest))
        return plan
    if profile=="ossdd-candidates":
        if (ossdd_review is None or any(x is not None for x in (ossdd_component,ossdd_base_model,ossdd_catalog,
                ossdd_max_patches,ossdd_cdse_snapshot,*review_inputs)) or verify_ossdd_source):
            raise ValueError("ossdd-candidates requires exact --ossdd-review only")
        dest=run/"ossdd-candidates.json"
        plan.append(step("ossdd-candidates",["reports/review_ossdd_candidates.py","--review",str(ossdd_review),
                    "--output",str(dest)],dest))
        return plan
    if profile=="ossdd-review":
        if (ossdd_component is None or any(x is None for x in review_inputs) or
                any(x is not None for x in (ossdd_catalog,ossdd_base_model,ossdd_max_patches,ossdd_cdse_snapshot)) or verify_ossdd_source):
            raise ValueError("ossdd-review requires exact --ossdd-component, --ossdd-geometry, --ossdd-association and --ossdd-metadata only")
        dest=run/"ossdd-review.json"
        plan.append(step("ossdd-review",["reports/review_ossdd.py","--component",str(ossdd_component),
                    "--geometry",str(ossdd_geometry),"--association",str(ossdd_association),
                    "--metadata",str(ossdd_metadata),"--output",str(dest)],dest))
        return plan
    if ossdd_cdse_snapshot is not None and profile!="ossdd-metadata":
        raise ValueError("CDSE snapshot requires ossdd-metadata")
    if profile=="ossdd-metadata":
        if ossdd_component is None or ossdd_base_model is None or ossdd_catalog is not None or verify_ossdd_source or ossdd_max_patches is not None:
            raise ValueError("ossdd-metadata requires exact --ossdd-component and --ossdd-base-model; no pilot limit")
        dest=run/"ossdd-metadata.json"
        args=["scripts/recover_ossdd_metadata.py","--component",str(ossdd_component),"--base-model",str(ossdd_base_model),"--output",str(dest)]
        if ossdd_cdse_snapshot is not None:
            args+=["--cdse-snapshot",str(ossdd_cdse_snapshot)]
        plan.append(step("ossdd-metadata",args,dest))
        return plan
    if profile not in ("ossdd-association","ossdd-geometry") and (ossdd_component is not None or ossdd_max_patches is not None):
        raise ValueError("OSSDD component/pilot options require ossdd-association or ossdd-geometry")
    if profile == "ossdd-geometry":
        if ossdd_component is None or ossdd_catalog is not None or verify_ossdd_source:
            raise ValueError("ossdd-geometry requires exact --ossdd-component")
        if ossdd_max_patches is not None and ossdd_base_model is None:
            raise ValueError("OSSDD pilot limit requires --ossdd-base-model")
        dest = run / "ossdd-geometry.json"
        plan.append(step("ossdd-geometry", ["scripts/measure_ossdd.py", "--component", str(ossdd_component),
                                           "--output", str(dest)],dest))
        if ossdd_base_model is None:
            return plan
    if profile in ("ossdd-association","ossdd-geometry"):
        if ossdd_component is None or ossdd_base_model is None or ossdd_catalog is not None or verify_ossdd_source:
            raise ValueError("ossdd-association requires exact --ossdd-component and --ossdd-base-model only")
        if ossdd_max_patches is not None and (type(ossdd_max_patches) is not int or ossdd_max_patches <= 0):
            raise ValueError("Expected positive --ossdd-max-patches")
        dest = run / "ossdd-association.json"
        args = ["scripts/register_ossdd.py", "--component", str(ossdd_component),
                "--base-model", str(ossdd_base_model), "--output", str(dest)]
        if ossdd_max_patches is not None:
            args += ["--max-patches", str(ossdd_max_patches)]
        plan.append(step("ossdd-association", args, dest))
        return plan
    if profile != "ossdd-vtor" and (ossdd_catalog is not None or ossdd_base_model is not None or verify_ossdd_source):
        raise ValueError("OSSDD component options require ossdd-vtor")
    if profile == "ossdd-vtor":
        if ossdd_catalog is None:
            raise ValueError("ossdd-vtor requires an exact --ossdd-catalog")
        dest = run / "ossdd-vtor.json"
        args = ["scripts/build_ossdd_vtor.py", "--catalog", str(ossdd_catalog), "--output", str(dest)]
        if ossdd_base_model is not None:
            args += ["--base-model", str(ossdd_base_model)]
        if verify_ossdd_source:
            args += ["--verify-source"]
        plan.append(step("ossdd-vtor", args, dest))
        return plan
    if profile == "ossdd":
        dest = run / "ossdd.json"
        plan.append(step("ossdd-ingestion", ["scripts/setup_ossdd.py", "--offline", "--output", str(dest)], dest))
        return plan
    if profile == "dataset-pipeline":
        if mode not in ("canonical","enhanced") or type(seed) is not int or not 0<test_fraction<1:
            raise ValueError("Invalid dataset pipeline options")
        dest=run/"dataset-pipeline.json"
        args=["scripts/build_dataset.py","--mode",mode,"--seed",str(seed),"--test-fraction",str(test_fraction),
              "--workers",str(workers or 4),"--enhancement-version",enhancement_version,"--output",str(dest)]
        if catalog_only:args.append("--catalog-only")
        if skip_split:args.append("--skip-split")
        plan.append(step("dataset-pipeline",args,dest))
        if mode == "enhanced" and not catalog_only and not skip_split:
            audit = run/"benchmark-audit.json"
            audit_args = ["scripts/audit_benchmark.py", "--receipt", str(dest),
                          "--artifacts", str(run/"benchmark-audit"), "--output", str(audit)]
            if compare_receipt is not None:
                audit_args += ["--compare", str(compare_receipt)]
            plan.append(step("benchmark-audit", audit_args, audit))
        return plan
    if "setup" in ops:
        plan += [step("setup", ["scripts/setup_dataset.py", "--offline"] + (["--canonical-only"] if canonical_only else [])),
                 collect("setup-evidence", "integrity")]
    if "integrity" in ops:
        plan += [collect("integrity-evidence", "integrity")]
    if "enhancements" in ops:
        plan += [step("enhancements", ["scripts/build_enhancements.py", "--offline"]),
                 collect("enhancements-evidence", "enhancements")]
    if "vqa-unsplit" in ops:
        plan += [step("vqa-unsplit", ["scripts/create_vqa_samples.py","--enhancement-version",enhancement_version]),
                 collect("vqa-unsplit-evidence","vqa",["--enhancement-version",enhancement_version])]
    if "split-data" in ops:
        args = ["--split-version", split_version] if split_version!="v1" else []
        if explicit:
            args += ["--import-lock", str(explicit)]
        pre = args + (["--allow-new-split"] if allow_new else [])
        execute = pre
        plan += [collect("benchmark-plan", "benchmark-plan", pre),
                 step("benchmark", ["scripts/experimental_split.py", *execute]),
                 collect("benchmark-evidence", "benchmark", ["--plan", str(run / "benchmark-plan.json")])]
        if verify_reuse:
            # Verify completed receipt reuse against the same frozen membership.
            plan += [step("benchmark-repeat", ["scripts/experimental_split.py", *args]),
                     collect("benchmark-repeat-evidence", "benchmark", ["--plan", str(run / "benchmark-plan.json")])]
    for kind in ops:
        if kind in ENHANCEMENT_CHECKS:
            extra = ["--enhancement-version", enhancement_version]
            if repeat:
                extra.append("--repeat")
            if release:
                extra.append("--release")
            if workers is not None:
                extra += ["--workers", str(workers)]
            plan.append(collect(kind+"-evidence", kind, extra))
        elif kind in ("geometry", "angular"):
            plan.append(collect(kind+"-evidence", kind, ["--split-version", split_version]))
    if "vqa" in ops:
        plan += [step("vqa", ["scripts/create_vqa_samples.py", "--split-version", split_version]),
                 collect("vqa-evidence", "vqa", ["--split-version", split_version])]
    return plan


def child_environment():
    env = dict(os.environ)
    # Avoid passing explicit GitHub tokens to scientific subprocesses.
    # This is not a sandbox; local credentials may still be accessible to code.
    for key in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_DEBUG"):
        env.pop(key, None)
    env.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    return env


def emit(data):
    if hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    else:
        sys.stdout.write(data.decode("utf-8", errors="replace"))
        sys.stdout.flush()


def display_path(path):
    """Normalize only display strings. Keep Windows extended paths for file operations."""
    from opensarship.acquisition import ordinary_path
    return os.path.normpath(ordinary_path(path))


def stage_line(data, tag):
    """Keep path lines clickable, including UNC shares and paths with spaces."""
    line = data.decode("utf-8", errors="replace").rstrip("\r\n")
    if not line.strip():
        return b""
    if line.startswith("[VTOR"):
        return data
    label, sep, value = line.partition(": ")
    path = value if sep else line
    if os.path.isabs(path) or re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", path):
        prefix = ((f"{tag} INFO | " if tag else "") + label + ":\n") if sep else ""
        return (prefix + display_path(value if sep else line) + "\n").encode()
    return (f"{tag} INFO | " if tag else "").encode() + data


def concise_stage(data, tag, label):
    """Keep detailed diagnostics in the log, including the original per-field summaries."""
    prefix = f"{tag} INFO | "
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        return b""
    if not text.startswith(prefix):
        return data
    line = text[len(prefix):]
    if line.startswith(("Processing: ", "Starting: ")):
        return b""
    if label in ("Golden dataset and preparation", "Independent golden dataset ETL") and re.match(r"^(?:  |Step \d+ of 8 complete)", line):
        return b""
    for start, title, fields in (
        ("Orientation candidates: {", "Orientation", ("candidate_count", "reversal_count", "approved_directional_labels")),
        ("Omission summary: {", "Retained", ("retained_observations", "retained_images")),
        ("all {", "Geometry", ("valid_controls", "candidate_geometry", "compatible_images")),
    ):
        if line.startswith(start):
            counts = dict(re.findall(r"'([a-z_]+)': (\d+)(?=[,}])", line))
            if all(k in counts for k in fields):
                items = [f"{int(counts[k]):,} {k.removeprefix('retained_').replace('_', ' ')}" for k in fields]
                return (prefix+title+" | "+" | ".join(items)+"\n").encode()
    return data


class LiveProgress:
    """One transient tqdm bar for the child process, even for nested loops."""
    bar = None

    def close(self):
        if self.bar is not None:
            self.bar.close()
            sys.stdout.flush()  # tqdm writes text, the child tee writes bytes.
            self.bar = None

    def update(self, data, tag):
        from tqdm import tqdm
        label, count, total, details, elapsed, done = json.loads(data.split(b" ", 1)[1])
        if self.bar is None or self.bar.desc != label:
            self.close()
            self.bar = tqdm(desc=label, total=total, file=sys.stdout, leave=False, dynamic_ncols=True,
                            unit="item", mininterval=0, delay=0.1)
            self.bar.start_t -= elapsed
            self.bar.last_print_t = self.bar.start_t
        self.bar.postfix = details.removeprefix(" | ")
        self.bar.update(count - self.bar.n)
        if done:
            self.close()
            suffix = f"/{total:,}" if total is not None else ""
            return f"{tag} PROGRESS | {label} | {count:,}{suffix}{details} | {elapsed:.1f} s\n".encode()


def run_command(argv, log, *, root=ROOT, silence_seconds=30, color="auto", progress="auto"):
    """Tee child output, tracking complete stage labels even across pipe chunks."""
    vtor = any(arg in VTOR_PROFILES or Path(arg).name in ("build_dataset.py", "audit_benchmark.py") for arg in argv)
    ossdd = any(Path(arg).name in ("setup_ossdd.py","build_ossdd_vtor.py","register_ossdd.py",
                                  "measure_ossdd.py","recover_ossdd_metadata.py","review_ossdd.py","review_ossdd_candidates.py","finalize_ossdd.py")
                for arg in argv)
    structured = vtor or ossdd
    env = child_environment()
    if ossdd:
        env["OPENSARSHIP_STRUCTURED_PROGRESS"]="ossdd"
    live = structured and (progress == "always" or (progress == "auto" and sys.stdout.isatty()
                                             and os.environ.get("TERM") != "dumb"))
    env["OPENSARSHIP_LIVE_PROGRESS"] = "1" if live else "0"
    display = LiveProgress()
    with Path(log).open("xb") as sink:
        with subprocess.Popen(argv, cwd=root, shell=False, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=-1 if structured else 0,
                              env=env) as child:
            chunks = queue.Queue(maxsize=128)
            def reader():
                try:
                    while True:
                        data = child.stdout.readline() if structured else child.stdout.read(8192)
                        if not data:
                            break
                        chunks.put(data)
                finally:
                    chunks.put(None)
            threading.Thread(target=reader, daemon=True).start()
            started = time.monotonic()
            activity = ""
            stage_start = started
            try:
                while True:
                    heartbeat = False
                    try:
                        data = chunks.get(timeout=silence_seconds)
                    except queue.Empty:
                        heartbeat = True
                        now = time.monotonic()
                        if activity:
                            tag, label = activity
                            data = f"{tag} RUNNING | {label} | {now-stage_start:.1f} s elapsed\n".encode()
                        else:
                            data = f"[RUNNING | waiting for output | {now-started:.1f} s total]\n".encode()
                    if data is None:
                        break
                    state = "RUNNING" if heartbeat else None
                    if live and data.startswith(b"@VTOR_PROGRESS "):
                        data = display.update(data, activity[0] if activity else "[OSSDD]" if ossdd else "[VTOR]")
                        if data is None:
                            continue
                    else:
                        display.close()
                    # Child ANSI codes are never written into durable logs.
                    data = re.sub(rb"\x1b\[[0-9;]*m", b"", data)
                    if vtor and not heartbeat:
                        data = data.replace(b"\r\n", b"\n")
                        match = re.fullmatch(r"(\[VTOR \d+\]) (RUNNING|PASSED|FAILED|CANCELLED|SKIPPED) \| (.*)",
                                             data.decode(errors="replace").rstrip())
                        if match:
                            state = match[2]
                            activity = (match[1], match[3]) if state == "RUNNING" else ""
                            if activity:
                                data = b"\n" + data
                            stage_start = time.monotonic()
                        else:
                            data = stage_line(data, activity[0] if activity else "")
                    sink.write(data)
                    sink.flush()
                    if activity and not state:
                        data = concise_stage(data, *activity)
                    if structured or state:
                        # Color every recognized status in terminal output only.
                        data = re.sub(rb"\b(?:"+b"|".join(k.encode() for k in STATUS_COLORS)+rb")\b",
                                      lambda m: status_text(m[0].decode(), color).encode(), data)
                    emit(data)
                return child.wait()
            except BaseException:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                raise
            finally:
                display.close()


def pytest_counts(path):
    root = ET.parse(path).getroot()
    suites = [s for s in root.iter("testsuite") if not s.findall("testsuite")]
    if not suites:
        raise ValueError("Missing pytest JUnit results")
    counts = {k: sum(int(s.get(k, "0")) for s in suites) for k in ("tests", "failures", "errors", "skipped")}
    return {"tests": counts["tests"], "failed": counts["failures"], "errors": counts["errors"],
            "skipped": counts["skipped"], "passed": counts["tests"]-counts["failures"]-counts["errors"]-counts["skipped"]}


def markdown(report):
    lines = ["# OpenSARShip local validation", "", f"State: **{report['state']}**",
             f"Commit: `{report['commit']}`", f"Profile: {report['profile']}", f"Run: {report['run_id']}",
             f"Software: {report.get('software_version', 'legacy')}", f"Experimental split: {report.get('split_version', 'v1')}",
             f"Enhancement input: {report.get('enhancement_version', 'v1')}",
             f"Python: {report['python']}", f"OS: {report['platform']}", ""]
    if report["profile"] in VTOR_PROFILES:
        lines = [line for line in lines if not line.startswith("Experimental split:")]
        local = report["steps"][-1].get("local", {})
        total = sum(s.get("seconds", 0) for s in report["steps"])
        lines += [f"**Total measured time** {total:.1f} s", "", "| Step | Status | Seconds |", "|---|---|---:|"]
        for item in report["steps"]:
            lines.append(f"| {item['name']} | {item['state']} | {item.get('seconds', '—')} |")
        if local.get("stage_seconds"):
            metrics = report["steps"][-1].get("metrics", {})
            lines += ["", "## Scientific coverage", ""]
            for key, title in (("canonical_files_verified", "Canonical files"), ("observations", "Source targets"),
                               ("processing_targets", "Processing targets"), ("processing_images", "Processing images"),
                               ("relations_verified", "Verified relations"), ("measurement_fields", "Measurement fields"),
                               ("reproduced_relations", "Reproduced relations"),
                               ("reproduced_measurement_fields", "Reproduced measurement fields"),
                               ("vqa_samples", "Unsplit VQA samples"), ("vqa_skipped", "Skipped image-question pairs")):
                if key in metrics:
                    lines.append(f"- {title} · {metrics[key]:,}")
            if local.get("rebuild_snapshot"):
                lines += ["", "## Verified snapshot", "", f"`{local['rebuild_snapshot']}`",
                          "", f"Prepared ETL · {local['preparation']}"]
                if local.get("independent_rebuild"):
                    lines += ["", "Matched a fresh reconstruction from the golden dataset, including imagery and masks."]
            if "workers" in local:
                lines += ["", f"Workers per parallel operation · {local['workers']}"]
            if local.get("peak_process_bytes"):
                lines += [f"Peak process memory · {local['peak_process_bytes']/2**30:.2f} GiB"]
            if local.get("release"):
                lines += ["", "## Downstream checks", "", local["release"]["summary"]]
                frozen = local["release"].get("frozen", {})
                if "membership_status" in frozen:
                    lines += ["", f"- Frozen membership and leakage · {frozen['membership_status']}",
                              f"- Partitioned VQA · {frozen['partition_vqa_status']}"]
            slowest = max(local["stage_seconds"], key=local["stage_seconds"].get)
            lines += ["", f"Longest stage · {slowest} · {local['stage_seconds'][slowest]:,.1f} s",
                      "", "<details>", "<summary>Stage timings, throughput and counters</summary>", "",
                      "| Stage | Seconds |", "|---|---:|"]
            lines += [f"| {name} | {seconds:.1f} |" for name, seconds in local["stage_seconds"].items()]
            if local.get("stage_throughput"):
                lines += ["", "## Throughput", "", "| Stage | Operation | Items | Items/s |", "|---|---|---:|---:|"]
                for stage, loops in local["stage_throughput"].items():
                    for op in loops:
                        lines.append(f"| {stage} | {op['operation']} | {op['items']:,} | {op['items_per_second']:,.1f} |")
            lines += ["", "### All counters", "", "| Measure | Result |", "|---|---:|"]
            for item in report["steps"]:
                lines += [f"| {k.replace('_', ' ')} | {v:,} |" for k,v in item.get("metrics", {}).items()]
            lines += ["", "</details>"]
        lines += ["", "See `validation_report.json` for commands, fingerprints and detailed results."]
        for item in report["steps"]:
            if item.get("error"):
                lines += ["", f"Inspect `{item['name']}.log`.", "", "~~~text", item["error"], "~~~"]
        return "\n".join(lines) + "\n"
    for s in report["steps"]:
        lines += [f"## {s['name']} — {s['state']}", "", f"Command: `{command_text(s['argv'])}`",
                  f"Exit code: {s.get('exit_code')}; seconds: {s.get('seconds')}", f"Log: {s.get('log', 'not run')}", ""]
        for key, value in {**s.get("metrics", {}), **s.get("digests", {})}.items():
            lines.append(f"- {key}: {value}")
        if s["name"] == "benchmark-audit" and s.get("local"):
            lines += ["", "Audit report directory:", f"`{s['local']['report_directory']}`", "", "Class grouping diagnostic:", f"`{s['local']['diagnostic']}`"]
            comparison = s["local"].get("comparison")
            if comparison is not None:
                outcome = "IDENTICAL" if comparison["identical_digests"] and comparison["identical_metrics"] else "REVIEW DIFFERENCES"
                lines += ["", f"Prior receipt comparison: **{outcome}** ({comparison['compared_digests']} digests)."]
        if s.get("error"):
            lines += ["", "Local diagnostic:", "", "~~~text", s["error"], "~~~"]
    lines += ["", "Researcher acceptance: pending. This is execution evidence, not a release approval."]
    return "\n".join(lines) + "\n"


def save(run, report):
    write_json(run / "validation_report.json", report)
    dest = run / "validation_report.md"
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(markdown(report), encoding="utf-8")
    tmp.replace(dest)


def parse_options():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile", type=canonical_profile, default=None,
                   help="Default: dataset-pipeline. Profiles: " + ", ".join(PROFILES))
    p.add_argument("--mode",choices=("canonical","enhanced"),help="v0.20 canonical or enhanced model")
    p.add_argument("--catalog-only",action="store_true",help="Stop after verified VTOR model")
    p.add_argument("--skip-split",action="store_true",help="Stop after unsplit VQA")
    p.add_argument("--seed",type=int,help="Group-stratified split seed (default 42)")
    p.add_argument("--test-fraction",type=float,help="Approximate TEST fraction (default 0.2)")
    p.add_argument("--sentinel1-scene-plan", type=Path, help="Exact manifest-bound v0.21 scene_plan.csv")
    p.add_argument("--sentinel1-selection", choices=("first","pilot"), help="Verify first or all three previously acquired GRD pilot products")
    p.add_argument("--ossdd-catalog", type=Path, help="Exact existing OSSDD source catalog (ossdd-vtor only)")
    p.add_argument("--ossdd-base-model", type=Path, help="Optional exact existing VTOR model for composition")
    p.add_argument("--ossdd-component", type=Path, help="Exact structural component for OSSDD registration, geometry or metadata")
    p.add_argument("--ossdd-geometry",type=Path,help="Exact previously verified OSSDD geometry artifact (review only)")
    p.add_argument("--ossdd-association",type=Path,help="Exact previously verified OSSDD association artifact (review only)")
    p.add_argument("--ossdd-metadata",type=Path,help="Exact previously verified OSSDD metadata artifact (review only)")
    p.add_argument("--ossdd-candidates",type=Path,help="Exact verified OSSDD candidate report (final only)")
    p.add_argument("--ossdd-review",type=Path,help="Exact verified OSSDD analytical review (candidates only)")
    p.add_argument("--ossdd-cdse-snapshot",type=Path,help="Exact previously retrieved CDSE metadata snapshot (offline replay only)")
    p.add_argument("--ossdd-max-patches", type=int, help="Positive deterministic pilot patch limit")
    p.add_argument("--verify-ossdd-source", action="store_true", help="Also rehash pinned OSSDD ZIP and extracted files")
    p.add_argument("--compare-receipt", type=Path, help="Compare the complete enhanced benchmark against an earlier dataset-pipeline.json")
    p.add_argument("--repeat", action="store_true", help="Compare with an independent temporary rebuild from the golden dataset")
    p.add_argument("--canonical-only", action="store_true", help="With setup, rebuild ETL from exact existing golden data without archive access or source writes")
    p.add_argument("--workers", type=int, choices=range(1, 9), help="Rebuild worker limit (default 4, serial 1)")
    p.add_argument("--release", action="store_true", help="Check VTOR, VQA and any frozen splits locally")
    p.add_argument("--expect-commit", help="Require this exact 40-character Git SHA")
    p.add_argument("--dry-run", action="store_true", help="Show commands and exit without creating reports or executing pipeline")
    p.add_argument("--yes", action=argparse.BooleanOptionalAction, help="Run without prompting (default for vtor-rebuild only)")
    p.add_argument("--publish", action="store_true", help="Publish only allowlisted aggregate evidence to release-series GitHub issue and commit status")
    p.add_argument("--show-public-payload",action="store_true",help="Print the complete sanitized GitHub tables even with --yes")
    p.add_argument("--import-lock", type=Path, help="Explicit previously approved frozen lock")
    p.add_argument("--allow-new-split", action="store_true", help="Retired historical option")
    p.add_argument("--enhancement-version",default=None,help="Named unsplit enhancement input")
    p.add_argument("--split-version", default="v1", help="Named experimental split version (v1 historical, v2 etc. isolated)")
    p.add_argument("--verify-reuse", action="store_true", help="Run split-data twice and compare checkpoint and lock hashes")
    for option in ("progress", "color"):
        p.add_argument("--"+option, choices=("auto", "always", "never"))
    a = p.parse_args()
    # Historical --repeat/--release invocations remain readable and explicit.
    if a.profile is None:
        a.profile="vtor-rebuild" if a.repeat or a.release else "dataset-pipeline"
    if a.profile=="full":
        a.profile="dataset-pipeline"
    if a.profile == "sentinel1-acquisition" and a.sentinel1_scene_plan is None:
        p.error("sentinel1-acquisition requires --sentinel1-scene-plan")
    if a.profile != "sentinel1-acquisition" and (a.sentinel1_scene_plan is not None or a.sentinel1_selection is not None):
        p.error("Sentinel-1 options require sentinel1-acquisition")
    review_inputs=(a.ossdd_geometry,a.ossdd_association,a.ossdd_metadata)
    if a.profile!="ossdd-review" and any(x is not None for x in review_inputs):
        p.error("OSSDD review artifacts require ossdd-review")
    if a.ossdd_cdse_snapshot is not None and a.profile!="ossdd-metadata":
        p.error("CDSE snapshot requires ossdd-metadata")
    if a.profile not in ("ossdd-association","ossdd-geometry","ossdd-metadata","ossdd-review") and (a.ossdd_component is not None or a.ossdd_max_patches is not None):
        p.error("OSSDD component/pilot options require ossdd-association or ossdd-geometry")
    if a.profile!="ossdd-candidates" and a.ossdd_review is not None:
        p.error("--ossdd-review requires ossdd-candidates")
    if a.profile!="ossdd-final" and a.ossdd_candidates is not None:
        p.error("--ossdd-candidates requires ossdd-final")
    if a.profile=="ossdd-final":
        if (a.ossdd_candidates is None or any(x is not None for x in (a.ossdd_component,a.ossdd_base_model,a.ossdd_catalog,
                a.ossdd_max_patches,a.ossdd_cdse_snapshot,a.ossdd_review,*review_inputs)) or a.verify_ossdd_source):
            p.error("ossdd-final requires exact --ossdd-candidates only")
    elif a.profile=="ossdd-candidates":
        if (a.ossdd_review is None or any(x is not None for x in (a.ossdd_component,a.ossdd_base_model,a.ossdd_catalog,
                a.ossdd_max_patches,a.ossdd_cdse_snapshot,*review_inputs)) or a.verify_ossdd_source):
            p.error("ossdd-candidates requires exact --ossdd-review only")
    elif a.profile=="ossdd-review":
        if (a.ossdd_component is None or any(x is None for x in review_inputs) or
                any(x is not None for x in (a.ossdd_catalog,a.ossdd_base_model,a.ossdd_max_patches,a.ossdd_cdse_snapshot)) or a.verify_ossdd_source):
            p.error("ossdd-review requires exact --ossdd-component, --ossdd-geometry, --ossdd-association and --ossdd-metadata only")
    elif a.profile=="ossdd-metadata":
        if a.ossdd_component is None or a.ossdd_base_model is None or a.ossdd_catalog is not None or a.verify_ossdd_source or a.ossdd_max_patches is not None:
            p.error("ossdd-metadata requires exact --ossdd-component and --ossdd-base-model; no pilot limit")
    elif a.profile == "ossdd-geometry":
        if a.ossdd_component is None or a.ossdd_catalog is not None or a.verify_ossdd_source:
            p.error("ossdd-geometry requires exact --ossdd-component")
        if a.ossdd_max_patches is not None and (a.ossdd_base_model is None or a.ossdd_max_patches <= 0):
            p.error("OSSDD pilot limit must be positive and requires --ossdd-base-model")
    elif a.profile == "ossdd-association":
        if a.ossdd_component is None or a.ossdd_base_model is None or a.ossdd_catalog is not None or a.verify_ossdd_source:
            p.error("ossdd-association requires exact --ossdd-component and --ossdd-base-model")
        if a.ossdd_max_patches is not None and a.ossdd_max_patches <= 0:
            p.error("--ossdd-max-patches must be positive")
    elif a.profile == "ossdd-vtor":
        if a.ossdd_catalog is None:
            p.error("ossdd-vtor requires --ossdd-catalog")
    elif a.ossdd_catalog is not None or a.ossdd_base_model is not None or a.verify_ossdd_source:
        p.error("OSSDD component options require ossdd-vtor")
    pipeline=a.profile=="dataset-pipeline"
    if (a.mode is not None or a.catalog_only or a.skip_split or a.seed is not None or a.test_fraction is not None) and not pipeline:
        p.error("Dataset mode and stratification options require dataset-pipeline")
    a.mode=a.mode or "enhanced";a.seed=42 if a.seed is None else a.seed
    a.test_fraction=.2 if a.test_fraction is None else a.test_fraction
    if not 0<a.test_fraction<1:
        p.error("TEST fraction must be between 0 and 1")
    if a.compare_receipt is not None:
        if not pipeline or a.mode != "enhanced" or a.catalog_only or a.skip_split:
            p.error("--compare-receipt requires complete enhanced validation")
        a.compare_receipt = a.compare_receipt.resolve()
        if not a.compare_receipt.is_file():
            p.error("Prior pipeline receipt does not exist")
    rebuild=a.profile in ("vtor-rebuild","dataset-pipeline")
    if (a.repeat or a.release) and a.profile!="vtor-rebuild":
        p.error("--repeat and --release require vtor-rebuild")
    if a.workers and not rebuild:
        p.error("--workers requires a dataset rebuild")
    if a.yes is None:
        a.yes=rebuild
    # MSYS terminals can appear as pipes to Windows Python.
    live = (rebuild or a.profile.startswith("ossdd")) and "MSYSTEM" in os.environ and os.environ.get("TERM") != "dumb"
    a.progress = a.progress or ("always" if live else "auto")
    a.color = a.color or ("always" if live and "NO_COLOR" not in os.environ else "auto")
    ops = operations(a.profile)
    if set(ops).intersection({"split-data","vqa","vqa-unsplit"}):
        p.error("Historical split/VQA execution is retired. Use dataset-pipeline (optionally --skip-split) or the exact-model scripts.")
    if a.enhancement_version is None:
        a.enhancement_version = "unsplit_v1" if (LOCAL_ONLY - {"sentinel1-acquisition","ossdd", "ossdd-vtor", "ossdd-association", "ossdd-geometry", "ossdd-metadata", "ossdd-review", "ossdd-candidates", "ossdd-final"}).intersection(ops) else "v1"
    if LOCAL_ONLY.intersection(ops) and a.publish:
        p.error(f"{a.profile} is local only. No publication authorized.")
    if a.canonical_only and "setup" not in ops:
        p.error("--canonical-only requires a setup operation")
    if not re.fullmatch(r"(?:unsplit_)?v[1-9][0-9]*", a.enhancement_version):
        p.error("Invalid enhancement version")
    if a.enhancement_version!="v1" and not set(ops).intersection({"dataset-pipeline", "vqa-unsplit", *ENHANCEMENT_CHECKS}):
        p.error("Enhancement version requires an enhancement-based profile")
    if not re.fullmatch(r"(?:split_)?v[1-9][0-9]*", a.split_version):
        p.error("Invalid split version")
    if a.split_version != "v1" and not set(ops).intersection({"split-data","geometry","angular","vqa"}):
        p.error("Split version requires a split-dependent operation")
    if (a.import_lock or a.allow_new_split or a.verify_reuse) and "split-data" not in ops:
        p.error("Split options require an experimental split operation")
    if a.import_lock and a.allow_new_split:
        p.error("Choose an explicit prior lock or allow a new split, not both")
    if a.import_lock:
        a.import_lock = a.import_lock.resolve()
        if not a.import_lock.is_file():
            p.error("Explicit lock does not exist")
    return a, ops, p


def main():
    a, ops, p = parse_options()
    sha, branch, dirty, origin_matches = checkout()
    if dirty:
        p.error("Working tree is not clean; review git status. No commands executed.")
    if a.expect_commit and sha != a.expect_commit:
        p.error(f"Expected commit {a.expect_commit}; checked out {sha}")
    if a.publish and not origin_matches:
        p.error("Publication is restricted to the OpenSARShip-Research origin")
    spec = importlib.util.find_spec("opensarship")
    if spec is None or not spec.origin or not Path(spec.origin).resolve().is_relative_to(ROOT / "src/opensarship"):
        p.error("Select the existing environment with this checkout installed editable (python -m pip install -e .)")
    software_version = version_at_commit(ROOT, sha)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    base = ROOT / "reports/validation"
    run = base / run_id
    plan = make_plan(a.profile, run, explicit=a.import_lock, allow_new=a.allow_new_split,
                     verify_reuse=a.verify_reuse, split_version=a.split_version, enhancement_version=a.enhancement_version,
                     canonical_only=a.canonical_only, repeat=a.repeat, release=a.release, workers=a.workers,
                     mode=a.mode,catalog_only=a.catalog_only,skip_split=a.skip_split,seed=a.seed,test_fraction=a.test_fraction,
                     compare_receipt=a.compare_receipt, ossdd_catalog=a.ossdd_catalog,
                     ossdd_base_model=a.ossdd_base_model, verify_ossdd_source=a.verify_ossdd_source,
                     ossdd_component=a.ossdd_component, ossdd_max_patches=a.ossdd_max_patches,
                     ossdd_cdse_snapshot=a.ossdd_cdse_snapshot, ossdd_geometry=a.ossdd_geometry,
                     ossdd_association=a.ossdd_association, ossdd_metadata=a.ossdd_metadata, ossdd_review=a.ossdd_review, ossdd_candidates=a.ossdd_candidates,
                     sentinel1_scene_plan=a.sentinel1_scene_plan, sentinel1_selection=a.sentinel1_selection)
    print(f"OpenSARShip | Local validation\n{'='*42}\n"
          f"Branch       : {branch}\nCommit       : {sha}\n"
          f"\nPython\n{display_path(sys.executable)}\n\nWorking directory\n{display_path(ROOT)}\n"
          f"Profile: {a.profile}\n\nValidation plan")
    for i, step in enumerate(plan, 1):
        detail = "" if a.yes and not a.dry_run else ": " + command_text(step["argv"])
        print(f"{i}. {step['name']}{detail}")
    if a.profile == "dataset-pipeline":
        print(f"Dataset model | {a.mode} | seed {a.seed} | TEST fraction {a.test_fraction:g} | workers {a.workers or 4}")
    if a.profile == "vtor-rebuild":
        print(f"Offline rebuild | Golden dataset only | Worker limit {a.workers or 4}")
        if a.repeat:
            print("Independent comparison | Fresh ETL and imagery in temporary storage")
        if a.release:
            print("Local release checks | Catalog, graph, VQA and available frozen splits")
    print("\nNo automatic fetch, pull, install, commit, push or merge.")
    print("Canonical writes:", "not requested (canonical-only setup)" if a.canonical_only else ("setup may perform verified staged recovery" if "setup" in ops else "not requested"))
    if "split-data" in ops:
        print("New split:", "explicitly authorized if no lock exists" if a.allow_new_split else "prohibited")
        print("Historical membership replay only")
    print("Software:", software_version, "| Enhancement input:", a.enhancement_version)
    if set(ops).intersection({"split-data", "geometry", "angular", "vqa"}):
        print("Experimental split:", a.split_version)
    print("GitHub publication:", f"aggregate public {series(software_version)} issue + commit status" if a.publish else "OFF")
    if a.dry_run:
        return 0
    if not a.yes and input("\nExecute this plan? [y/N] ").strip().lower() != "y":
        print(f"{status_text('CANCELLED', a.color)} before execution.")
        return 2
    base.mkdir(parents=True, exist_ok=True)
    guard = base / ".run_lock"
    try:
        guard.mkdir()
    except FileExistsError:
        print(f"{status_text('BLOCKED', a.color)}: Another validation run or stale lock exists. Inspect before removing.\n" + display_path(guard))
        return 2
    try:
        run.mkdir()
        report = {"schema": "opensarship-local-validation-v1", "run_id": run_id,
                  "commit": sha, "branch": branch, "software_version": software_version,
                  "split_version": a.split_version, "enhancement_version": a.enhancement_version, "profile": a.profile, "state": "RUNNING",
                  "python": platform.python_version(), "python_executable": sys.executable,
                  "platform": platform.platform(), "origin_matches": origin_matches,
                  "commit_verified": False, "started_utc": utc(), "steps": [
                      {**s, "state": "PENDING"} for s in plan]}
        save(run, report)
        write_json(base / "latest.json", {"report": str((run / "validation_report.json").relative_to(ROOT).as_posix())})
        result = 0
        current = None
        try:
            for i, step in enumerate(report["steps"], 1):
                current = step
                step.update(state="RUNNING", started_utc=utc(), log=str(run / (step["name"] + ".log")))
                save(run, report)
                print(f"\n[{i}/{len(plan)}] {status_text('RUNNING', a.color)} | {step['name']}", flush=True)
                t = time.monotonic()
                try:
                    code = run_command(step["argv"], step["log"], color=a.color, progress=a.progress)
                    step["exit_code"] = code
                    if step["name"] == "pytest" and (run / "pytest.xml").exists():
                        step["metrics"] = pytest_counts(run / "pytest.xml")
                    if code != 0:
                        raise RuntimeError(f"Command exited with status {code}; inspect {step['log']}")
                    if step["name"] == "pytest":
                        if step.get("metrics", {}).get("tests", 0) <= 0:
                            raise RuntimeError("No JUnit test results")
                    if step["name"] == "benchmark-plan":
                        step["local"] = read_json(step["evidence"])
                    elif step["evidence"]:
                        evidence = read_json(step["evidence"])
                        step.update({k: evidence[k] for k in ("metrics", "digests", "local")})
                    if step["name"] == "benchmark-repeat-evidence":
                        prior = next(s for s in report["steps"] if s["name"] == "benchmark-evidence")
                        if step["digests"] != prior["digests"]:
                            raise RuntimeError("Repeated benchmark changed checkpoint or lock hashes")
                    if a.profile in VTOR_PROFILES and step["name"] == a.profile+"-evidence":
                        step["evidence"] = str(run / "validation_report.json")
                    step["state"] = "PASSED"
                except KeyboardInterrupt:
                    step["state"] = "CANCELLED"
                    raise
                except Exception:
                    step["state"] = "BLOCKED" if step["name"] == "benchmark-plan" else "FAILED"
                    step["error"] = traceback.format_exc()
                    raise
                finally:
                    step.update(seconds=round(time.monotonic() - t, 3), ended_utc=utc())
                    save(run, report)
                    # Retire only this fresh run's transient handoff after the atomic save.
                    if a.profile in VTOR_PROFILES and step["name"] == a.profile+"-evidence" and step["state"] == "PASSED":
                        (run / f".{a.profile}.pending").unlink()
                    print(f"[{i}/{len(plan)}] {status_text(step['state'], a.color)} | {step['name']} | {step['seconds']:.1f} s", flush=True)
            report["state"] = "PASSED"
        except KeyboardInterrupt:
            report["state"], result = "CANCELLED", 130
        except Exception:
            report["state"] = current["state"] if current and current["state"] in ("FAILED", "BLOCKED") else "FAILED"
            report["error"] = traceback.format_exc()
            result = 2 if report["state"] == "BLOCKED" else 1
        finally:
            try:
                end_sha, _, end_dirty, end_origin = checkout()
                report["commit_verified"] = end_sha == sha and not end_dirty and end_origin == origin_matches
            except Exception:
                report["commit_verified"] = False
            if not report["commit_verified"]:
                report["state"], result = "BLOCKED", 2
                report["identity_error"] = "Git commit or clean working tree could not be verified after execution"
            report["ended_utc"] = utc()
            save(run, report)
            print(f"\nVALIDATION {status_text(report['state'], a.color)}", flush=True)
            if report["state"] == "PASSED" and a.release:
                print(report["steps"][-1]["local"]["release"]["summary"])
            for label, name in (("Local report", "validation_report.json"), ("Markdown", "validation_report.md")):
                print(label, display_path((run / name).resolve()), sep="\n", flush=True)
        if a.publish and report["commit_verified"]:
            from publish_validation import publish
            try:
                # --publish authorized the destination; --yes explicitly approves
                # the payload without a second prompt, otherwise preview it.
                published = publish(run / "validation_report.json", yes=a.yes, show_payload=a.show_public_payload)
                if not published:
                    print("Publication skipped; local report available.")
                else:
                    print(f"PUBLICATION {status_text('PASSED', a.color)}", flush=True)
            except Exception as exc:
                print(f"PUBLICATION {status_text('FAILED', a.color, sys.stderr)} (local validation result retained):", exc, file=sys.stderr)
                if result == 0:
                    result = 3
        return result
    finally:
        guard.rmdir()


if __name__ == "__main__":
    raise SystemExit(main())
