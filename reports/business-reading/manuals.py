"""Frozen manual datasets. No application source, accounts or running services."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
OP = BASE / "openproject-17.9.11"
OD = BASE / "odoo-18"
SRC = BASE.parents[1] / "src"
sys.path.insert(0, str(OP))
sys.path.insert(0, str(SRC))
from review_binding import fingerprint

RUNS = ("run_1", "run_2", "run_3")
MODEL = "glm-5.3"
EFFORT = "low"
ARCHIVE = OP / "production_iteration_v5_results.json"
SNAPSHOT = OP / "ablation_input_A_raw_documents.txt"
STUDY = BASE / "manual-comparison"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def sources(project):
    ref = load(project / "reference.json")
    if project == OD:
        return {spec["file"]: (OD / "manuals" / (key + ".rst")).read_text(encoding="utf-8")
                for key, spec in ref["materials"].items()}
    if project != OP:
        raise ValueError(project)
    lines = {key: [] for key in ref["materials"]}
    for line in SNAPSHOT.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([A-Z])(\d+) \| (.*)", line)
        if match:
            dest = lines[match[1]]
            dest.extend([""] * (int(match[2]) - 1 - len(dest)))
            dest.append(match[3])
    return {spec["file"]: "\n".join(lines[k]) for k, spec in ref["materials"].items()}


def freeze():
    manifest = {"model": MODEL, "effort": EFFORT, "runs": RUNS,
                "archive_sha256": sha(ARCHIVE.read_text()),
                "reader": {s: sha((SRC / "overauth" / s).read_text())
                           for s in ("business_model.py", "engine.py")}}
    for project in (OP, OD):
        docs = sources(project)
        reference = load(project / "reference.json")
        for case in reference["cases"]:
            for ref in case["refs"]:
                line = docs[reference["materials"][ref[0]]["file"]].splitlines()[int(ref[1:]) - 1]
                if not line.strip():
                    raise ValueError(ref)
        manifest[project.name] = {"reference": sha(encoded(reference)),
                                  "sources": {f: sha(s) for f, s in docs.items()}}
    path = STUDY / "manifest.json"
    if not path.exists():
        save(path, manifest)
    if fingerprint(load(path)) != fingerprint(manifest):
        raise ValueError("Snapshot or document reader changed. Start a separate experiment.")
    return fingerprint(manifest)


def extract():
    from overauth.business_model import extract_business_model
    from overauth.engine import Model
    from time import monotonic

    lock = freeze()
    docs = sources(OD)
    for run in RUNS:
        dest = STUDY / OD.name / (run + ".json")
        if dest.exists():
            existing = load(dest)
            if existing["manifest"] != lock or existing["status"] != "extracted":
                raise ValueError(f"Check existing run {dest}")
            continue
        model = Model("claude_cli", model=MODEL, effort=EFFORT, timeout=240)
        start = monotonic()
        graph = extract_business_model(model, [], {}, docs, 3)
        entry = {"manifest": lock, "status": graph["status"],
                 "duration_seconds": round(monotonic()-start, 2),
                 "model_calls": model.calls, "business_model": graph}
        save(dest, entry)
        print(run, graph["status"], graph["grounded_rule_count"],
              graph["root_review_summary"], entry["duration_seconds"], flush=True)


if __name__ == "__main__":
    extract()
