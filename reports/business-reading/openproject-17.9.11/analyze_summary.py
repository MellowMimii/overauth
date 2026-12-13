"""Check ratings against the exact reading materials and publish per-run counts."""
import argparse
from collections import Counter
from pathlib import Path
import json

import ablation_runner as qa
import passage_study
import quote_study
import summary_study
from review_binding import blanks, checked, LABELS

ROOT = Path(__file__).resolve().parent
NAMES = {"D":"普通业务摘要","E":"侧重角色与流程的摘要",
         "BQ":"首轮材料加存档引文","CQ":"主控材料加存档引文",
         "F":"主控材料加等长对照段落","G":"主控材料加相关段落"}

def load(p):
    return json.loads(p.read_text(encoding="utf-8"))

def collect(folder):
    pending, selected, runs = {}, {}, {}
    ref = qa.REFERENCE
    cases = {c["id"]:c for c in ref["cases"]}
    for group in NAMES:
        for i in range(1,4):
            name = group+str(i)
            d = load(folder / (name+".json"))
            if (d["id"],d["model"],d["effort"],d["qa_system_hash"]) != (
                    name,qa.MODEL,qa.EFFORT,qa.sha(qa.SYSTEM)):
                raise ValueError("Settings changed for "+name)
            if group in ("D","E"):
                if d["source_hash"] != summary_study.ORIGINAL_SHA:
                    raise ValueError("Wrong manual for "+name)
                if d["task"] != summary_study.TASK.format(summary_study.FOCUS[group]) or d["system"]!=summary_study.SYSTEM:
                    raise ValueError("Unexpected summary instruction "+name)
                text = d["summary"]["text"]
                if d["summary"]["sha256"] != qa.sha(text):
                    raise ValueError("Modified summary "+name)
            elif group in ("BQ","CQ"):
                text = quote_study.material(group[0])
            else:
                if tuple(d["primary_cases"]) != passage_study.CASES or tuple(d["lines"]) != passage_study.LINES[group]:
                    raise ValueError("Changed passage conditions")
                text = passage_study.material(group)
            if qa.sha(json.dumps(qa.user_payload(text),ensure_ascii=False,sort_keys=True))!=d["qa"]["prompt_sha256"]:
                raise ValueError("Question set changed for "+name)
            records = blanks(ref,group,str(i),d["qa"],material=text,model=d["model"],effort=d["effort"])
            runs[name] = dict(group=group, run=i, chars=len(text),input_hash=qa.sha(text),
                              total_answers=len(d["qa"]["answers"]))
            for a in d["qa"]["answers"]:
                cid=a["id"]
                if cid not in d.get("primary_cases",cases):
                    continue
                key=f"{group}/{i}/{cid}"
                pending[key]=records[key]
                selected[key]=dict(group=group,run=i,expected=cases[cid]["expected"],**a)
    return pending,selected,runs

def counts(rows):
    freq=Counter(r["grade"] for r in rows)
    return {k:freq[k] for k in LABELS}

def publish(folder):
    pending,selected,runs=collect(folder)
    ratings=checked(pending,load(folder/"reviews.json"))
    reviewed = [dict(**row,**ratings[k]) for k,row in selected.items()]
    metrics={}
    for group in NAMES:
        group_rows=[r for r in reviewed if r["group"]==group]
        per_run=[]
        for i in range(1,4):
            batch=[r for r in group_rows if r["run"]==i]
            rec=runs[group+str(i)]
            rec["grades"]=counts(batch)
            per_run.append(rec["grades"]["完整"])
        metrics[group]={"name":NAMES[group],"n":len(group_rows),"per_run":per_run,
                        "total":counts(group_rows),"by_topic":{p:counts([r for r in group_rows if r["id"][0]==p])
                            for p in "PDM" if any(r["id"][0]==p for r in group_rows)}}
        print(group,metrics[group]["per_run"],metrics[group]["total"],metrics[group]["by_topic"]["P"])
    result=dict(model=qa.MODEL,scope="F 和 G 只评价预先指定的 P03、P05、P06，其他条件每轮评价全部 18 道题。",runs=runs,
                metrics=metrics,reviewed=reviewed)
    summary_study.write(folder/"evaluation.json",result)
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,default=ROOT/"summary_control")
    p.add_argument("--template",action="store_true",help="Create a fresh blank rating sheet, with answer fingerprints.")
    args=p.parse_args()
    if args.template:
        template,_,_=collect(args.folder)
        with (args.folder/"pending.json").open("x",encoding="utf-8") as f:
            json.dump(template,f,ensure_ascii=False,indent=2)
    else:
        publish(args.folder)
