"""Paired reading check on one frozen text. Deliberately targeted, not a blind benchmark."""
from pathlib import Path
import argparse
import re
from summary_study import OUT, SOURCE, ORIGINAL_SHA, write
import ablation_runner as qa

CASES = ("P03", "P05", "P06")
LINES = {
    "F": ("P106","P107","P110","P191"),
    "G": ("P93","P152","P155","P157"),
}
BASE_HASH = "089e6dd8bacc1a5decf500c94146deaf0ad2cf402632ceb262ef0b050ca51245"
def material(tag):
    source = SOURCE.read_text(encoding="utf-8")
    frozen = (OUT/"ablation_input_C_root_planned_business_model.txt").read_text(encoding="utf-8")
    if qa.sha(frozen) != BASE_HASH or qa.sha(source) != ORIGINAL_SHA:
        raise ValueError("Study source changed")
    lines = {line.split(" | ",1)[0]:line.strip() for line in source.splitlines()
             if re.match(r"^P\d+ \| ", line)}
    extra = "\n".join(lines[ref] for ref in LINES[tag])
    if len(extra) != 851:
        raise ValueError("Passage length mismatch")
    return frozen + "\n\n" + extra

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("runs",nargs="+")
    args=parser.parse_args()
    args.output.mkdir(exist_ok=True,parents=True)
    for name in args.runs:
        if not re.fullmatch("[FG][123]",name):
            raise ValueError(name)
        path=args.output/(name+".json")
        if path.exists():
            raise FileExistsError(path)
        text=material(name[0])
        response=qa.call_model(name,1,text)
        if response["status"]!="completed":
            raise RuntimeError("Incomplete response "+name)
        write(path,dict(id=name,model=qa.MODEL,effort=qa.EFFORT,
                        qa_system_hash=qa.sha(qa.SYSTEM),primary_cases=CASES,
                        lines=LINES[name[0]],chars=len(text),qa=response))
        print(name,len(text),len(response["answers"]),"answers",flush=True)
