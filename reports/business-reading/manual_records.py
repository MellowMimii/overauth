"""Build anonymous review items and bind each to the exact input, answer and rubric."""
import re
from functools import lru_cache

from manuals import (OP, OD, MODEL, EFFORT, RUNS, ARCHIVE, STUDY, load, sha, encoded,
                     fingerprint, sources, freeze)
from manual_answers import SYSTEM, GROUPS, request, output
from manual_judge import SYSTEM as REVIEW_SYSTEM
from review_binding import blanks


def archive_inputs():
    import revised_pipeline_runner as old
    data = load(ARCHIVE)
    ref = load(OP / "reference.json")
    docs = sources(OP)
    # V5 source hash includes six unused placeholder lines beyond the last
    # frozen one-time meeting passage. No text is added.
    docs[ref["materials"]["O"]["file"]] += "\n" * 6
    if (sha(encoded(docs)) != data["source_sha256"] or
            sha(encoded(ref)) != data["reference_sha256"] or
            (data["model"], data["effort"]) != (MODEL, EFFORT) or
            set(data["business_model_runs"]) != set(RUNS)):
        raise ValueError("Archived sources, reference or model changed")
    for run in RUNS:
        graph = data["business_model_runs"][run]["business_model"]
        for condition, with_excerpts in (("production_graph", False),
                                         ("production_graph_plus_sources", True)):
            response = data["conditions"][condition][run]
            material = old.graph_material(graph, docs, with_excerpts)
            if sha(encoded(old.user_payload(material))) != response["prompt_sha256"]:
                raise ValueError(f"{condition}/{run}: prompt changed")
            yield condition, run, material, response


def new_inputs(project):
    lock = freeze()
    for run in RUNS:
        for condition in GROUPS:
            answer = load(output(project, run, condition))
            payload, schema = request(project, run, condition)
            if (answer["prompt_sha256"] != fingerprint([SYSTEM, payload, schema])
                    or answer["manifest"] != lock
                    or (answer["model"], answer["effort"]) != (MODEL, EFFORT)):
                raise ValueError(f"{project.name}/{run}/{condition}: experiment changed")
            yield condition, run, payload["material"], answer


@lru_cache(maxsize=None)
def paragraphs(project):
    # RST wraps sentences over multiple lines. Resolve each cited line to
    # its non-empty paragraph. Markdown paragraphs in the OP archive are single lines.
    docs = sources(project)
    index = {}
    for code, spec in load(project / "reference.json")["materials"].items():
        lines = docs[spec["file"]].splitlines()
        for i, text in enumerate(lines):
            if not text.strip():
                continue
            lo = hi = i
            if project == OD:
                while lo > 0 and lines[lo-1].strip():
                    lo -= 1
                while hi+1 < len(lines) and lines[hi+1].strip():
                    hi += 1
            index[code+str(i+1)] = " ".join(s.strip() for s in lines[lo:hi+1])
    return index


def tags(refs, reference, legacy):
    found = []
    for raw in refs:
        if legacy:
            for letter, spec in reference["materials"].items():
                m = re.search(re.escape(spec["file"]) + r":(\d+(?:,\d+)*)", raw)
                if m:
                    found.extend(letter+number for number in m[1].split(","))
        else:
            found.extend(re.findall(r"\b[A-Z]\d+\b", raw))
    return list(dict.fromkeys(found))


def items(project, legacy=False):
    reference = load(project / "reference.json")
    index = paragraphs(project)
    result = {}
    for condition, run, material, response in (archive_inputs() if legacy else new_inputs(project)):
        batch = blanks(reference, condition, run, response,
                       material=material, model=MODEL, effort=EFFORT)
        answers = {a["id"]: a for a in response["answers"]}
        for case in reference["cases"]:
            row = answers[case["id"]]
            key = "/".join([condition, run, case["id"]])
            refs = tags(row["evidence_refs"], reference, legacy)
            refs = [tag for tag in refs if tag in index and (legacy or
                    re.search(r"\b" + tag + r"\b", material))]
            example = dict(question=case["scenario"], expected=case["expected"],
                           answer=row["answer"],
                           citations=list(dict.fromkeys(index[tag] for tag in refs)))
            result[key] = {
                "digest": fingerprint([batch[key]["digest"], example, REVIEW_SYSTEM, MODEL, EFFORT]),
                "item": example, "resolved_refs": refs}
    return result
