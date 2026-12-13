"""Optional single-reader calibration on Odoo only. Never reads answer keys."""
import json, hashlib, sys
from pathlib import Path
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent/"openproject-17.9.11"))
from reading_iteration import (ask, object_schema, array_schema, string_schema, InvalidReading,
                               ReadingCallFailed, MODEL, EFFORT)

def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf8")

def main():
    dest=BASE/"pilot"
    dest.mkdir(exist_ok=True)
    if (dest/"D.json").exists() and (dest/"answers.json").exists():
        raise SystemExit("Pilot already saved. Use score.py to recompute.")
    answers={}
    calls=json.loads((dest/"calls.json").read_text(encoding="utf8"))["stages"] if (dest/"calls.json").exists() else []
    prompt="请独立完成这次企业运营演算。按要求填入实际值。读全所给材料，只答本阶段的题目。不可调用工具。"
    for stage in "ABCD":
        page = json.loads((BASE/f"paper/O/{stage}.json").read_text(encoding="utf8"))
        req = {"paper":page}
        if stage=="B":
            req.update(earlier_paper=before,earlier_submission=answers.copy())
        if stage=="A":
            before=page
        schema=object_schema(**{
            item["id"]:object_schema(value=string_schema(60 if stage=="D" else 30),reason=string_schema(180),
                refs=array_schema(string_schema(8),0,24 if stage=="D" else 14)) for item in page["questions"]})
        def validate(data):
            if not isinstance(data,dict) or set(data)!=set(schema["properties"]):
                raise InvalidReading("question_set")
            return data
        sha=hashlib.sha256(json.dumps([prompt,req,schema],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        if (dest/(stage+".json")).exists():
            assert next(c for c in calls if c["stage"]==stage)["request_sha256"]==sha
            answers.update(validate(json.loads((dest/(stage+".json")).read_text(encoding="utf8"))))
            continue
        try:
            out,history=ask('paper_O_'+stage,prompt,req,schema,validate,timeout=160)
        except ReadingCallFailed as err:
            dump(dest/"error.json",dict(stage=stage,model=MODEL,calls=err.attempts))
            raise
        calls.append(dict(stage=stage,request_sha256=sha,attempts=history))
        answers.update(out)
        dump(dest/"calls.json",dict(model=MODEL,effort=EFFORT,stages=calls))
        dump(dest/(stage+".json"),out)
    dump(dest/"answers.json",answers)

if __name__=='__main__':
    main()
