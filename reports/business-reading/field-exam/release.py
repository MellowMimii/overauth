"""Export exactly one phase, without solutions or future materials."""
import argparse, json, hashlib
from pathlib import Path
BASE=Path(__file__).resolve().parent


def release(project, phase, out):
    name=f"paper/{project}/{phase}.json"
    data=(BASE/name).read_bytes()
    lock=json.loads((BASE/"judge/manifest.json").read_text(encoding="utf8"))
    if hashlib.sha256(data).hexdigest()!=lock[name]:
        raise ValueError(name)
    page=json.loads(data)
    docs=page.pop("documents")
    rules=page.pop("rules")
    if rules:
        docs={"规则":rules,**docs}
    out.mkdir(parents=True,exist_ok=False)
    def put(filename,value):
        (out/filename).write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    page["catalog"]=[]
    for n,(group,rows) in enumerate(docs.items(),1):
        meta=dict(stage=project+phase,group=group,file=f"part-{n:02}.json",
                  cases=sorted({r.get("case","全部") for r in rows}))
        page["catalog"].append(meta)
        put(meta["file"],dict(stage=project+phase,group=group,records=rows))
    put("root.json",page)
    put("answers.blank.json",{q["id"]:dict(value="",refs=[],reason="",used=[]) for q in page["questions"]})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project",choices=list("TEO"))
    parser.add_argument("phase",choices=list("ABCD"))
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    release(args.project,args.phase,args.out)
