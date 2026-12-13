"""Same questions, same model. Only the material varies between conditions."""
import copy
import random
import re

from manuals import (OP, OD, STUDY, ARCHIVE, RUNS, MODEL, EFFORT,
                     sources, freeze, load, save, encoded, sha, fingerprint)
import ablation_runner as original
from reading_iteration import ask, InvalidReading, ReadingCallFailed

GROUPS = ("manual", "rules", "quoted")
SYSTEM = original.SYSTEM + "证据一律写成资料字母加行号，每个行号单独一项。"
INSTRUCTION = "请逐题作答，直接给出业务规则和依据。一个问题有多个条件时分别回答。"


def lines(project):
    ref = load(project / "reference.json")
    docs = sources(project)
    return {key + str(i): text for key, spec in ref["materials"].items()
            for i, text in enumerate(docs[spec["file"]].splitlines(), 1)
            if text.strip()}


def entry(project, run):
    if project == OP:
        return load(ARCHIVE)["business_model_runs"][run]
    return load(STUDY / project.name / (run + ".json"))


def material(project, run, condition):
    numbered = lines(project)
    if condition == "manual":
        return "\n".join(f"{k} | {v}" for k, v in numbered.items())
    if condition not in GROUPS:
        raise ValueError(condition)
    graph = entry(project, run)["business_model"]
    if graph["source_scope"]["application_files"] or graph["status"] != "extracted":
        raise ValueError(f"{project.name}/{run}: incomplete document-only run")
    mapping = {v["file"]: k for k, v in load(project / "reference.json")["materials"].items()}
    rows = []
    for rule in graph["rules"]:
        if (rule["root_review_status"] not in {"supported", "root_added"}
                or rule["evidence_status"] != "grounded"):
            continue
        refs = []
        for cite in rule["evidence"]:
            tag = mapping[cite["file"]] + str(cite["line"])
            if cite["quote"].strip() != numbered[tag].strip():
                raise ValueError(f"{project.name}/{run}: bad citation {tag}")
            refs.append(tag)
        if not refs:
            raise ValueError("Missing source for rule")
        row = {"refs": refs, "statement": rule["result"]}
        if condition == "quoted":
            row["quotes"] = [numbered[tag] for tag in refs]
        rows.append(row)
    if not rows:
        raise ValueError("No rules")
    return encoded(rows)


def request(project, run, condition):
    cases = load(project / "reference.json")["cases"]
    schema = copy.deepcopy(original.SCHEMA)
    rows = schema["properties"]["answers"]
    rows["minItems"] = rows["maxItems"] = len(cases)
    rows["items"]["properties"]["id"]["enum"] = [c["id"] for c in cases]
    payload = {"task": INSTRUCTION, "material": material(project, run, condition),
               "scenarios": [{k: c[k] for k in ("id", "scenario")} for c in cases]}
    return payload, schema


def output(project, run, condition):
    return STUDY / project.name / f"{run}_{condition}.json"


def answer(project, run, condition, lock):
    dest = output(project, run, condition)
    payload, schema = request(project, run, condition)
    ids = [c["id"] for c in payload["scenarios"]]
    info = {"manifest": lock, "model": MODEL, "effort": EFFORT,
            "input_sha256": sha(payload["material"]),
            "prompt_sha256": fingerprint([SYSTEM, payload, schema])}
    if dest.exists():
        existing = load(dest)
        if any(existing[k] != v for k,v in info.items()):
            raise ValueError(f"Incompatible result {dest}")
        if existing["status"] == "completed":
            return
        previous = existing["model_calls"]
    else:
        previous = []

    def validate(data):
        rows = data.get("answers") if isinstance(data, dict) else None
        if (not isinstance(rows, list) or [r.get("id") for r in rows] != ids or
                any(not r.get("answer", "").strip() or not isinstance(r.get("evidence_refs"), list)
                    for r in rows)):
            raise InvalidReading("malformed_answers")
        return rows

    try:
        answers, calls = ask(dest.stem, SYSTEM, payload, schema, validate, timeout=210)
        save(dest, dict(info, status="completed", answers=answers, model_calls=previous+calls))
    except ReadingCallFailed as error:
        save(dest, dict(info, status="failed", model_calls=previous+error.attempts))
        raise


if __name__ == "__main__":
    if (MODEL, EFFORT) != (original.MODEL, original.EFFORT):
        raise ValueError("Model changed")
    lock = freeze()
    for project in (OP, OD):
        for index, run in enumerate(RUNS):
            order = GROUPS[index:] + GROUPS[:index]
            if project == OD and not (STUDY / project.name / (run + ".json")).exists():
                print(f"{project.name} {run} pending extraction", flush=True)
                continue
            print(project.name, run, order, flush=True)
            for condition in order:
                answer(project, run, condition, lock)
