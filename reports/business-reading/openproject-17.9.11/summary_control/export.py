"""Export an offline copy of the documented reading experiment."""
import sys
from pathlib import Path
import json
import xlsxwriter

HERE=Path(__file__).resolve().parent
BASE=HERE.parent
sys.path.insert(0,str(BASE))
import analyze_summary as study
from review_binding import blanks,checked

def read(name):
    return json.loads((BASE/name).read_text(encoding="utf-8"))

ref=read('reference.json')
expected={q['id']:q['expected'] for q in ref['cases']}
raw=read("ablation_results.json")
old=read("ablation_reviews.json")
before={c["id"]:c for c in read("evaluation.json")["grade_table"]}
data=study.publish(HERE)
names={"A":"完整手册","B":"默认分组的存档","C":"主控分工的存档",**study.NAMES}
label=["完整","部分","遗漏","相反"]
rows=[]
pending={}
for key,runs in raw["conditions"].items():
    text=(BASE/f"ablation_input_{key}.txt").read_text(encoding="utf-8")
    for run,response in runs.items():
        pending.update(blanks(ref,key,run,response,material=text,model=raw["model"],effort=raw["effort"]))
        for a in response["answers"]:
            rows.append(dict(group=key[0],run=int(run[-1]),expected=expected[a["id"]],
                             **a,**old[f"{key}/{run}/{a['id']}"]))
checked(pending,old)
rows.extend(data["reviewed"])
def subset(group,cid="",run=0):
    return [r for r in rows if r['group']==group and r['id'].startswith(cid) and (not run or r['run']==run)]
def hits(items):
    return sum(x["grade"]=="完整" for x in items)

audit={}
for g,field in [('B','grade'),('C','control_grade')]:
    audit[g]={}
    for state in ['完整','部分','遗漏']:
        chosen=[r for r in subset(g) if before[r['id']][field]==state]
        audit[g][state]=study.counts(chosen)
study.summary_study.write(HERE/'intake_vs_answers.json',audit)

book=xlsxwriter.Workbook(str(BASE/'归因分析.xlsx'),{"strings_to_urls":False, "strings_to_formulas":False})
def fmt(**opts):
    return book.add_format(dict(font_name="Microsoft YaHei",font_size=11,font_color="#1E354A",
                                indent=1,text_wrap=True,valign="vcenter")|opts)
title=fmt(bg_color="#13334C",font_color="#FFFFFF",font_size=16,bold=True)
caption=fmt(bg_color="#E0EFED",font_color="#154D46")
head=fmt(bg_color="#1A666C",font_color="#FFFFFF",bold=True)
plain=[fmt(bg_color=x) for x in ["#FFFFFF","#F0F5FA"]]
colors={k:fmt(bg_color=bg,font_color=fg,bold=True) for k,bg,fg in [
    ("完整","#CEEFE4","#125344"),("部分","#FFF2D5","#805913"),
    ("遗漏","#F8E5D1","#8E491B"),("相反","#FDE0DD","#832932")]}
def sheet(name,subtitle,heads,widths,values,height,frozen=1):
    ws=book.add_worksheet(name)
    ws.hide_gridlines(2)
    ws.set_zoom(85)
    ws.freeze_panes(4,frozen)
    ws.set_landscape()
    ws.set_paper(8)
    ws.fit_to_pages(1,0)
    ws.repeat_rows(0,3)
    ws.set_footer("&L手册阅读实验   /   OpenProject 17.9.11&R&P / &N")
    for j,w in enumerate(widths):
        ws.set_column(j,j,w)
    ws.merge_range(0,0,0,len(heads)-1,"OpenProject 17.9.11     /     "+name,title)
    ws.merge_range(1,0,1,len(heads)-1,subtitle,caption)
    ws.set_row(0,37)
    ws.set_row(1,43)
    ws.set_row(2,8)
    ws.set_row(3,34)
    ws.write_row(3,0,heads,head)
    ws.autofilter(3,0,3+len(values),len(heads)-1)
    for i,vals in enumerate(values,4):
        ws.set_row(i,height)
        for j,v in enumerate(vals):
            ws.write(i,j,v,colors.get(v,plain[i%2]))
overview=[]
for g in names:
    s=subset(g)
    specs=["独立写三份摘要，每份读一次" if g in ("D","E") else "同一份材料读三次"]
    if g in ("F","G"):
        specs=["等长对照，选定三道题"]
    overview.append([g,names[g],*specs,*[hits(subset(g,run=i)) for i in (1,2,3)],
                     f"{hits(s)} / {len(s)}",f"{hits(s)/len(s):.1%}",*[sum(r["grade"]==k for r in s) for k in label[1:]]])
sheet("各组结果","单轮为完整回答数。F 和 G 每轮只评预先选定的 3 题，其他组各评 18 题。重复回答同一题不增加独立题目数。",
      ["组","输入材料","运行方式","轮一","轮二","轮三","完整 / 总数","完整率","部分","遗漏","相反"],
      [10,30,33,10,10,10,16,14,10,10,10],overview,48)
target=[r for r in rows if r['group'] in ("F","G")]
sheet("等长对照","基础材料和题目相同，每份材料追加同为 851 字符的四行手册文字。F 组加其他工时段落，G 组加相关段落。",
      ["组","轮次","题目","参考结论","实际回答","依据","判定","复核理由"],[9,9,10,31,63,26,12,44],
      [[r['group'],r['run'],r['id'],r['expected'],r['answer'],"、".join(r['evidence_refs']),r['grade'],r['reason']] for r in target],107,3)
ids=['A','B','C','D','E','BQ','CQ']
sheet("逐题对照","B、C 的原记录列为答题之前对概念和规则的判定。其余列为三次中完整回答的次数，取值为 0 至 3。",
      ["编号","预期业务规则","B 原记录","C 原记录",*ids],[10,51,16,16]+[10]*7,
      [[cid,exp,before[cid]['grade'],before[cid]['control_grade'],*[hits(subset(g,cid)) for g in ids]] for cid,exp in expected.items()],64,2)
trace=read('summary_control/trace.json')
facts=[]
for k,t in trace.items():
    for r in t['entries']:
        orig=r['original']
        facts.append([k,'、'.join(r["retained_ids"]),"、".join("P"+str(i) for i in r["claimed_lines"]),
                      orig.get('name',orig.get('action')),orig.get('description',orig.get('condition')),
                      '、'.join(r['retained_citations']) or "无"])
sheet("工时原始记录","列出两轮原始概念或规则中引用进度手册的条目。逐一核对字段，全部能在合并产物中找到。标注行号不代表原文支持整条陈述。",
      ["组","合并后编号","标注行号","原名称或动作","原说明或条件","保留行号"],[9,21,16,34,80,15],facts,80)
sheet("全部已评回答","包括原有 162 条和新评 234 条。可按组、题目、轮次或判定筛选。手册代码对应本地文档的原始行号。",
      ["组","轮次","题目","判定","参考答案","实际回答","依据标签","复核理由"],
      [9,9,10,12,34,71,35,54],[[r["group"],r["run"],r["id"],r["grade"],r["expected"],r["answer"],
        "、".join(r["evidence_refs"]),r["reason"]] for r in rows],118,4)
book.close()
print('Rows:',len(rows),audit)
