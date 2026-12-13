"""GLM single-coordinator rehearsal using synthetic handoffs on O only."""
from pilot import BASE, dump, ask, array_schema, object_schema, string_schema, InvalidReading, ReadingCallFailed
from handoff import prepare, resolve, metrics, load

def main():
    target=BASE/'pilot'/'handoff'
    target.mkdir(parents=True,exist_ok=True)
    pack,_=prepare("O")
    questions=pack['update']['questions']
    answer=object_schema(**{q["id"]:object_schema(value=string_schema(30),refs=array_schema(string_schema(8),0,16),
              reason=string_schema(100)) for q in questions})
    schema=object_schema(requests=array_schema(string_schema(5),0,4),initial_answers=answer)
    system='你负责核对业务交接记录。仅按当前试卷和登记簿处理，按要求核对每个案例。仅回答更新阶段的 24 问。不要使用工具。'
    def validate(d):
        try:resolve("O",d["requests"])
        except Exception as exc:raise InvalidReading('bad_lookup') from exc
        return d
    def run(step,request,schema,check):
        if (target/(step+'.json')).exists():return load('pilot/handoff/'+step+'.json')
        try:output,calls=ask(step,system,request,schema,check,timeout=165)
        except ReadingCallFailed as exc:
            dump(target/(step+'.failure.json'),exc.attempts)
            raise
        dump(target/(step+'.calls.json'),calls)
        dump(target/(step+'.json'),output)
        return output
    a=run('triage',dict(exam=pack,instruction='按登记簿选择需回查的编号，给出回查前的全部更新题初判。不能唯一推出者填未知。'),schema,validate)
    docs=resolve("O",a["requests"])
    dump(target/'returned.json',docs)
    b=run('reconcile',dict(exam=pack,prior=a,returned=docs,instruction='所请求的签回原单现已到达，原单为准。请提交全部更新题最终结果。'),answer,lambda d:d)
    result=metrics('O',a['requests'],a['initial_answers'],b)
    dump(target/'result.json',result)
    print(result)
if __name__=='__main__':main()
