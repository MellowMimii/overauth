"""Offline, content-bound ratings for reading experiments. Never reuse a stale human/AI judgment."""
from collections import Counter
from hashlib import sha256
import json

LABELS = ("完整", "部分", "遗漏", "相反")
def fingerprint(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
                             separators=(",",":")).encode()).hexdigest()

def blanks(reference, batch, run, response, *, material, model, effort):
    if response.get("status") != "completed":
        raise ValueError(f"{batch}/{run}: incomplete response")
    input_hash = sha256(material.encode()).hexdigest()
    if input_hash != response.get("input_sha256"):
        raise ValueError(f"{batch}/{run}: wrong source")
    cases = reference["cases"]
    questions = [q["id"] for q in cases]
    answers = response["answers"]
    if len(set(questions)) != len(questions) or Counter(x["id"] for x in answers) != Counter(questions):
        raise ValueError(f"{batch}/{run}: wrong, duplicate or missing answer IDs")
    mapping = {a["id"]:a for a in answers}
    shared = {"input":input_hash,"model":model,"effort":effort,
              "request":response["prompt_sha256"],"grading":reference["grading"]}
    records = {}
    for case in cases:
        cid = case["id"]
        key = f"{batch}/{run}/{cid}"
        answer = mapping[cid]
        if (not isinstance(answer.get("answer"),str) or not answer["answer"].strip()
                or not isinstance(answer.get("evidence_refs"),list)):
            raise ValueError(f"{key}: malformed response")
        records[key] = {"digest":fingerprint([key,shared,case,answer]),"grade":"","reason":""}
    return records

def checked(rows, reviews):
    if rows.keys() != reviews.keys():
        raise ValueError("Review keys do not match the response set")
    errors = [key for key,blank in rows.items() if reviews[key].get("digest") != blank["digest"]
              or reviews[key].get("grade") not in LABELS or not str(reviews[key].get("reason","")).strip()]
    if errors:
        raise ValueError("Unreviewed or changed responses: "+", ".join(errors[:10]))
    return reviews
