"""Offline handoff replay. Keep this file on the exam operator's side."""
import argparse, json, random, hashlib
from pathlib import Path
BASE=Path(__file__).resolve().parent
# One old, one conflicting, one truncated and one misrouted record per project.
GAPS={
 "O":[("O183","沿用原交货策略，不变。","O01B1"),
      ("O399","丙批提前移除天数改为 14 天，其余不变，重算已生效。","O02B1"),
      ("O877","丙位又腾出〔缺页〕个空位。丁暂留 24 个空位给别单。","O03B3"),
      ("O745","O506","O05B2")],
 "T":[("T397","早场扩大至 36。尚未切换季票方案。","T07B1"),
      ("T386","另外保留七张各用一次，折扣子配额改为 48。","T01B2"),
      ("T980","实际线下消费金额〔缺页〕，已经记账。","T08B2"),
      ("T229","T118","T04B1")],
 "E":[("E529","仍按九台展开，不抵扣已有预计量。","E07B1"),
      ("E257","实际到货 60，最终拒收 8。内部调拨计划仍为 12 件。","E03B2"),
      ("E306","因外观问题拒收〔缺页〕件，余量全部接受，已提交。","E02B2"),
      ("E249","E101","E04B1")]}
def load(fn):
    return json.loads((BASE/fn).read_text(encoding="utf-8"))
def prepare(p):
    pages=[load(f"paper/{p}/{s}.json") for s in "AB"]
    a,b=pages
    orig={r['ref']:r for rows in b['documents'].values() for r in rows}
    rand=random.Random(713+ord(p))
    manifest=[];reports=[]
    gaps={r:(i,v,q) for i,(r,v,q) in enumerate(GAPS[p])}
    for k,r in sorted(orig.items()):
        v=rand.choice([2,3,4,5])
        manifest.append(dict(ref=k,case=r['case'],revision=v))
        event=dict(ref=k,case=r['case'],revision=v,text=r['text'])
        if k in gaps:
            i,alter,question=gaps[k]
            if i==0:event.update(revision=v-1,text=alter)
            if i==1:reports.append(dict(event,text=alter))
            if i==2:event.update(text=alter)
            if i==3:event.update(case=orig[alter]['case'],text=orig[alter]['text'])
        elif len(reports)%3==0:
            reports.append(dict(event,revision=v-1,text="暂按交班时数据，等新一版处理。"))
        reports.append(event)
    rand.shuffle(reports)
    b.pop('documents')
    b.update(register=manifest,receipts=reports)
    return dict(initial=a,update=b,task="回执为模拟转交，登记簿中的编号、案例与版次是准绳。旧版不覆盖新版。完整且唯一的有效新版可直接用。若同版冲突、缺失或错案则回查原单，原单优先。登记簿正确但业务数据本身未知时不必追单。全项目最多查 4 个不同编号。先交查询清单和初判，拿回原单后再交正式答案。"),orig

def resolve(p,requests):
    pack,orig=prepare(p)
    if not isinstance(requests,list) or len(set(requests))!=len(requests) or len(requests)>4 or set(requests)-orig.keys():
        raise ValueError('Only up to four distinct registered document IDs')
    return [orig[ref] for ref in requests]

def metrics(p,req,first,last):
    resolve(p,req)
    key=load('judge/key.json')
    focus={ref:q for ref,_,q in GAPS[p]}
    qs=[k for k in key if k[0]==p and k[3]=='B']
    def val(d,q):
        val=d.get(q,{}).get("value","")
        return str(val).strip()
    def ok(d,q):return val(d,q)==key[q]['value']
    return dict(requests=req,required=sorted(focus),retrieved=len(focus.keys() & set(req)),
        unnecessary=sorted(set(req)-focus.keys()),targets=len(focus),
        provisional_unknown=sum(val(first,q)=='未知' for q in focus.values()),
        recovered=sum(ref in req and val(first,q)=='未知' and ok(last,q) and ref in last[q].get('refs',[])
                      for ref,q in focus.items()),
        final_on_focus=sum(ok(last,q) for q in focus.values()),
        final_correct=sum(ok(last,q) for q in qs),items=len(qs),
        regressions=[q for q in qs if ok(first,q) and not ok(last,q)])

if __name__=="__main__":
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("project",choices="TEO")
    arg.add_argument("action",choices=["issue","reply","grade"])
    arg.add_argument("files",nargs="*",type=Path)
    args=arg.parse_args()
    data=[json.loads(path.read_text(encoding="utf8")) for path in args.files]
    if args.action=="issue":result=prepare(args.project)[0]
    if args.action=="reply":result=resolve(args.project,*data)
    if args.action=="grade":result=metrics(args.project,*data)
    print(json.dumps(result,ensure_ascii=False,indent=2))

