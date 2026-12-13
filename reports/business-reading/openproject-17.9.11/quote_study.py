"""Matched readout of two frozen study inputs with their archived guide excerpts."""
import argparse
import json
from pathlib import Path
import ablation_runner as qa
from summary_study import OUT, write

def material(tag):
    old = next(OUT.glob(f"ablation_input_{tag}_*.txt")).read_text(encoding="utf-8")
    quotes = json.loads((OUT / "summary_control" / "archived_quotes.json").read_text(encoding="utf-8"))[tag]
    return old + "\n\n" + json.dumps(quotes, ensure_ascii=False, sort_keys=True, separators=(",",":"))

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("tag", choices=["B","C"])
    args = ap.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    text = material(args.tag)
    for i in range(1,4):
        tag = f"{args.tag}Q{i}"
        path = args.output / f"{tag}.json"
        if path.exists():
            raise FileExistsError(f"Use a new directory to protect {path}")
        data = qa.call_model(tag,i,text)
        if data["status"] != "completed":
            raise RuntimeError(f"Incomplete readout {tag}")
        write(path, {"id":tag,"model":qa.MODEL, "effort":qa.EFFORT,
                     "qa_system_hash":qa.sha(qa.SYSTEM),"qa":data})
        print(tag, len(data["answers"]), "answers", flush=True)
