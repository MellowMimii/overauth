"""Grade the frozen business exercises offline. Python 3.10+, standard library only."""
import argparse
import hashlib
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent


def read(path):
    def no_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key: " + key)
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=no_duplicates)


def load_exam(projects):
    for name, expected in read(BASE/"judge/manifest.json").items():
        if hashlib.sha256((BASE/name).read_bytes()).hexdigest() != expected:
            raise ValueError("Frozen file changed: " + name)
    key = read(BASE/"judge/key.json")
    items = {}
    for p in projects:
        for stage in "ABCD":
            page = read(BASE/f"paper/{p}/{stage}.json")
            if stage != "B":
                policy = {r["ref"] for r in page["rules"]}
                docs = {}
            for group, rows in page["documents"].items():
                for row in rows:
                    docs[row["ref"]] = row["case"]
            for row in page["questions"]:
                qid = row["id"]
                valid = policy | {ref for ref,cid in docs.items() if cid==row["case"]}
                if qid in items or not set(key[qid]["refs"]) <= valid:
                    raise ValueError(qid)
                items[qid] = (key[qid],valid)
    return dict(sorted(items.items()))


def stat(data):
    return dict(hit=sum(data),total=len(data))


def evaluate(items, submitted):
    if not isinstance(submitted,dict) or submitted.keys()-items.keys():
        raise ValueError("Unknown IDs or invalid submission. Check --projects")
    rows={}
    for qid, (gold,visible) in items.items():
        pred=submitted.get(qid,{})
        if not isinstance(pred,dict):
            raise ValueError(qid + " must be a JSON object")
        value=pred.get("value","")
        if type(value) not in {int,str}:
            raise ValueError(qid + " must have a string or integer as value")
        value=str(value).strip()
        refs=pred.get("refs",[])
        if not isinstance(refs,list) or not all(isinstance(r,str) for r in refs):
            raise ValueError(qid + " invalid refs")
        reason=pred.get("reason","")
        filled=bool(value)
        ok=filled and value==gold["value"]
        refset=set(refs)
        wanted=set(gold["refs"])
        match=filled and refset==wanted and len(refset)==len(refs)
        has_reason=isinstance(reason,str) and bool(reason.strip())
        rows[qid] = dict(answered=filled,correct=ok,reference_match=match,
            complete_form=bool(ok and match and has_reason),has_reason=has_reason,
            value=value,expected=gold["value"],invalid_refs=sorted(refset-visible),
            missing_refs=sorted(wanted-refset),extra_refs=sorted(refset-wanted),
            duplicate_refs=len(refs)-len(refset))
    def summarize(keys):
        keys=list(keys)
        return {k:stat([rows[q][k] for q in keys])
                for k in ("answered","correct","reference_match","complete_form")}
    pairs={q:q[:3]+"B"+q[4:] for q in rows if q[3]=="A"}
    dynamics={}
    for label,changed in (("changed",True),("unchanged",False)):
        subset=[(rows[a],rows[b]) for a,b in pairs.items()
                if (rows[a]["expected"]!=rows[b]["expected"])==changed]
        dynamics[label] = dict(both_correct=stat([a["correct"] and b["correct"] for a,b in subset]),
            after_correct_start=stat([b["correct"] for a,b in subset if a["correct"]]),
            wrong_to_right=sum(not a["correct"] and b["correct"] for a,b in subset),
            copied_wrong=sum(a["answered"] and a["value"]==b["value"] and not b["correct"]
                             for a,b in subset))
    by_case={c:summarize(q for q in rows if q[:3]==c) for c in sorted({q[:3] for q in rows})}
    result=dict(total=summarize(rows),
        project={p:summarize(q for q in rows if q[0]==p) for p in sorted({q[0] for q in rows})},
        stage={s:summarize(q for q in rows if q[3]==s) for s in "ABCD"},
        all_correct_cases=stat([d["correct"]["hit"]==d["correct"]["total"] for d in by_case.values()]),
        all_correct_by_case=by_case, pairs=dynamics,
        unknown=stat([r["correct"] for r in rows.values() if r["expected"]=="未知"]),
        false_unknown=sum(r["value"]=="未知" and r["expected"]!="未知" for r in rows.values()),
        rows=rows)
    return result


def check_plan(p,variant,value,reported,optimal_score):
    import sys
    sys.path.insert(0,str(BASE/"judge"))
    from verify_plans import DATA,normalize
    d=DATA[p]
    cap,units=normalize(p)
    if variant:
        cap=tuple(map(sum,zip(cap,d["delta"])))
        del units[d["drop"]]
    try:
        ids=[] if value=="无" else list(map(int,value.replace("，",",").split(",")))
    except ValueError:
        return {"feasible":False,"errors":["missing_or_bad_format"]}
    group=set(ids)
    errors=[]
    if len(ids)!=len(group):errors.append("duplicate")
    if group-units.keys():errors.append("unknown_or_withdrawn")
    if errors:return {"feasible":False,"errors":errors}
    used=[sum(units[n][j] for n in group) for j in range(4)]
    if not set(d["required"])<=group:errors.append("required")
    if any(a in group and b in group for a,b in d["ex"]):errors.append("exclusive")
    if any(a in group and b not in group for a,b in d["needs"]):errors.append("dependency")
    for j in range(4):
        if used[j]>cap[j]:errors.append("capacity_"+d["names"].split()[j])
    score=sum(units[n][-1] for n in group)
    return dict(feasible=not errors,errors=errors,used=used,capacity=cap,computed=score,
                consistent=reported==str(score),optimal_value=not errors and score==int(optimal_score),
                gap=None if errors else int(optimal_score)-score)


def trace_metrics(log,submitted,items,rows):
    # A receipt records observable outputs only. It cannot authenticate an agent.
    receipts={}
    required_files={}
    for p in sorted({q[0] for q in items}):
        for stage in "ABCD":
            packet=read(BASE/f"paper/{p}/{stage}.json")
            docs={**packet["documents"],"规则":packet["rules"]}
            if stage!="B":index={}
            for group,parts in docs.items():
                for part in parts:
                    index[part["ref"]]=(p+stage,group)
            for q in packet["questions"]:
                required_files[q["id"]]=dict(index)
    if not isinstance(log,list):raise ValueError("Trace expects list of receipts")
    for entry in log:
        name=entry["task"]
        worker=entry["worker"]
        if (not name.strip() or name in receipts or not worker.strip() or
                worker.lower()=="root" or not entry["summary"].strip()):
            raise ValueError("Invalid/duplicate receipt: "+name)
        stage=entry["stage"]
        if stage not in {k[0]+k[3] for k in items}:
            raise ValueError("Stage: "+stage)
        index=next(v for k,v in required_files.items() if k[0]+k[3]==stage)
        refs=set(entry["refs"])
        if not refs or any(index.get(r)!=(stage,entry["group"]) for r in refs):
            raise ValueError("Receipt references another packet: "+name)
        receipts[name]=(worker,refs,stage)
    tally={}
    for q,(gold,_) in items.items():
        index=required_files[q]
        needed=set(gold["refs"])
        groups={index[r] for r in needed}
        if len(groups)<2:continue
        received=set()
        actors=set()
        for task in submitted.get(q,{}).get("used",[]):
            actor,refs,stage=receipts[task]
            if stage!=q[0]+q[3] and not (q[3]=="B" and stage==q[0]+"A"):
                raise ValueError("Use outside released stage: "+task)
            hits=refs & needed & set(submitted[q].get("refs",[]))
            if hits:
                actors.add(actor)
                received.update(hits)
        tally[q]=dict(covered=needed<=received,contributors=len(actors),
                      missing=sorted(needed-received),
                      integrated=needed<=received and len(actors)>=2 and rows[q]["correct"])
    return dict(cross_packet=len(tally),two_contributors=stat([r["contributors"]>=2 for r in tally.values()]),
        receipt_coverage=stat([r["covered"] for r in tally.values()]),
        supported_correct=stat([r["integrated"] for r in tally.values()]),by_question=tally)


def grade(projects, submitted, trace=None):
    items=load_exam(projects)
    result=evaluate(items,submitted)
    result["plans"]={}
    for p in projects:
        for n,variant in ((7,0),(10,1)):
            q=p+"10D"+str(n)
            amount=result["rows"][p+"10D"+str(n-1)]
            result["plans"][q]=check_plan(p,variant,result["rows"][q]["value"],amount["value"],amount["expected"])
    if trace is not None:result["handoff"]=trace_metrics(trace,submitted,items,result["rows"])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("submission",type=Path)
    parser.add_argument("--projects",choices=["O","TE","T","E","TEO"],default="TEO")
    parser.add_argument("--trace",type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    res=grade(args.projects,read(args.submission),read(args.trace) if args.trace else None)
    if args.out:
        args.out.write_text(json.dumps(res,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps({k:v for k,v in res.items() if k not in {"rows","all_correct_by_case","handoff"}},
                     ensure_ascii=False,indent=2))
    if "handoff" in res:
        print({k:v for k,v in res["handoff"].items() if k!="by_question"})

