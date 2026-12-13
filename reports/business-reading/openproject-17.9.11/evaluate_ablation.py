#!/usr/bin/env python3
"""Publish the archived reading study only after checking the actual reviewed answers."""
from __future__ import annotations
import json
from collections import Counter
from review_binding import blanks, checked, LABELS
from pathlib import Path
import xlsxwriter

OUT = Path(__file__).parent
RESULT = json.loads((OUT / "ablation_results.json").read_text(encoding="utf-8"))
REF = json.loads((OUT / "reference.json").read_text(encoding="utf-8"))
CONDITIONS = [
    ("A_raw_documents", "A 原始手册"),
    ("B_first_run_business_model", "B 首轮业务模型"),
    ("C_root_planned_business_model", "C 主控分工业务模型"),
]
IDS = [x["id"] for x in REF["cases"]]

REVIEW_FILE = OUT / "ablation_reviews.json"
RUN_IDS = ("run_1", "run_2", "run_3")
def validated_reviews():
    pending = {}
    if set(RESULT["conditions"]) != {c for c,_ in CONDITIONS}:
        raise ValueError("Unexpected experiment")
    for condition, _ in CONDITIONS:
        material = (OUT / f"ablation_input_{condition}.txt").read_text(encoding="utf-8")
        runs = RESULT["conditions"][condition]
        if set(runs) != set(RUN_IDS):
            raise ValueError("This archive requires three complete responses per input")
        for run_name, response in runs.items():
            pending.update(blanks(REF, condition, run_name, response, material=material,
                                  model=RESULT["model"], effort=RESULT["effort"]))
    return checked(pending,json.loads(REVIEW_FILE.read_text(encoding="utf-8")))

reviews = validated_reviews()
def review(condition, run_name, cid):
    return reviews[f"{condition}/{run_name}/{cid}"]

SCORE_ROWS = {
    c:{cid:[review(c,r,cid)["grade"] for r in RUN_IDS] for cid in IDS}
    for c,_ in CONDITIONS
}

def make_stats(condition):
    runs = RESULT["conditions"][condition]
    out = {}
    for run_name, result in runs.items():
        counts = Counter(SCORE_ROWS[condition][case][int(run_name[-1])-1] for case in IDS)
        out[run_name] = {label: counts[label] for label in LABELS}
        out[run_name]["完整率"] = round(counts["完整"]/len(IDS),4)
        out[run_name]["有实质命中"] = counts["完整"]+counts["部分"]
    total = Counter()
    for run_name in runs:
        total.update(SCORE_ROWS[condition][case][int(run_name[-1])-1] for case in IDS)
    out["合计"] = {label: total[label] for label in LABELS}
    out["合计"]["完整率"] = round(total["完整"]/(len(IDS)*len(runs)),4)
    out["合计"]["有实质命中"] = total["完整"]+total["部分"]
    return out

case_rows = []
for case in REF["cases"]:
    row = dict(case)
    for condition, _ in CONDITIONS:
        run_grades = SCORE_ROWS[condition][case["id"]]
        row[condition] = run_grades
        row[condition + "_reason"] = " / ".join(dict.fromkeys(
            review(condition,r,case["id"])["reason"] for r in RUN_IDS))
    case_rows.append(row)

metrics = {condition: make_stats(condition) for condition, _ in CONDITIONS}
theme_metrics = {}
for condition, _ in CONDITIONS:
    theme_metrics[condition] = {}
    for prefix, theme_name in (("P","工时与进度"),("D","日期与排期"),("M","会议流转")):
        theme_ids=[case for case in IDS if case.startswith(prefix)]
        theme_metrics[condition][theme_name] = {}
        for label in LABELS:
            n=sum(SCORE_ROWS[condition][case][run_i] == label
                  for case in theme_ids for run_i in range(3))
            theme_metrics[condition][theme_name][label] = round(n/3,2)
consistency = {}
for condition, _ in CONDITIONS:
    consistency[condition] = sum(
        len(set(SCORE_ROWS[condition][case])) == 1 for case in IDS
    )
output = {
    "title": "OpenProject 业务理解三组对照实验逐项复核",
    "model": RESULT["model"],
    "effort": RESULT["effort"],
    "reference_sha256": RESULT["reference_sha256"],
    "input_hashes": {
        condition: RESULT["conditions"][condition]["run_1"]["input_sha256"]
        for condition, _ in CONDITIONS
    },
    "prompt_hashes_equal_within_condition": {
        condition: len({r["prompt_sha256"] for r in RESULT["conditions"][condition].values()}) == 1
        for condition, _ in CONDITIONS
    },
    "question_count": len(IDS),
    "repeat_count": 3,
    "metrics": metrics,
    "theme_average_per_run": theme_metrics,
    "stable_case_labels_out_of_18": consistency,
    "cases": case_rows,
    "extra_review": [{
        "condition":"C_root_planned_business_model",
        "case":"M03",
        "repeat":"run_1, run_2",
        "claim":"允许更改复制会议的状态",
        "finding":"输入所引材料仅支持副本默认设为 open，未支持用户能否更改副本状态。场景的主答案正确，额外陈述未据此加判为错误。",
    }],
    "limitations":[
        "A 组题目直接给出 18 个业务场景，评测的是 GLM-5.3 在定向问题下使用原文的能力，不代表它能自主发现全部业务场景。",
        "B、C 组分别读取一次已经生成的业务模型。本实验重复了下游答题，没有重复业务模型提取，因此不能把两份图谱的差异归因于主控分工机制。",
        "评测依据是 OpenProject 手册快照中的固定答案，没有独立业务专家复核，也没有执行真实应用操作。",
    ],
}
(OUT / "ablation_evaluation.json").write_text(
    json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

# Spreadsheet
book_path = OUT / "三组对照评分.xlsx"
wb = xlsxwriter.Workbook(str(book_path))
header = wb.add_format({"bold":True,"font_color":"#FFFFFF","bg_color":"#166668","text_wrap":True,"valign":"vcenter"})
normal = wb.add_format({"text_wrap":True,"valign":"top"})
center = wb.add_format({"align":"center","valign":"vcenter"})
good = wb.add_format({"bg_color":"#D7F5E6","font_color":"#125445","bold":True,"align":"center","valign":"vcenter"})
partial = wb.add_format({"bg_color":"#FFF2DC","font_color":"#875415","bold":True,"align":"center","valign":"vcenter"})
missing = wb.add_format({"bg_color":"#FAEACD","font_color":"#734816","bold":True,"align":"center","valign":"vcenter"})
wrong = wb.add_format({"bg_color":"#FFE1D9","font_color":"#902E30","bold":True,"align":"center","valign":"vcenter"})
status_fmt = {"完整":good,"部分":partial,"遗漏":missing,"相反":wrong}
summary = wb.add_worksheet("汇总")
summary.freeze_panes(1,1)
summary.set_column("A:A",30)
summary.set_column("B:B",16)
summary.set_column("C:C",16)
summary.set_column("D:D",16)
summary.set_column("E:E",16)
summary.set_column("F:F",38)
summary.write_row(0,0,["输入条件","完整","部分","遗漏","相反","每轮结果"],header)
for i,(condition,label) in enumerate(CONDITIONS,1):
    m=metrics[condition]
    complete=m["合计"]["完整"];part=m["合计"]["部分"];miss=m["合计"]["遗漏"];wrong_count=m["合计"]["相反"]
    runline="；".join(f"{n} {m[n]['完整']}/{m[n]['部分']}/{m[n]['遗漏']}/{m[n]['相反']}" for n in ("run_1","run_2","run_3"))
    summary.write_row(i,0,[label,complete,part,miss,wrong_count,runline],normal)
summary.set_default_row(48)
detail_height=76
summary.write_row(5,0,["标签顺序说明","完整、部分、遗漏、相反","","","","固定 18 题，每组重复三次"],normal)
summary.write_row(7,0,["输入条件","工时与进度完整数/6","日期与排期完整数/6","会议流转完整数/6"],header)
for i,(condition,label) in enumerate(CONDITIONS,8):
    tm=theme_metrics[condition]
    summary.write_row(i,0,[label,*[f"{tm[t]['完整']} / 6" for t in ("工时与进度","日期与排期","会议流转")]],normal)

detail=wb.add_worksheet("逐题对照")
detail.freeze_panes(1,2)
detail.set_default_row(detail_height)
detail.set_column("A:A",10);detail.set_column("B:B",38);detail.set_column("C:C",48)
detail.set_column("D:F",12);detail.set_column("G:G",20);detail.set_column("H:H",58)
detail.set_column("I:I",20);detail.set_column("J:J",58)
detail.write_row(0,0,["编号","场景","预期规则","A第1轮","A第2轮","A第3轮","B三轮","B评分理由","C三轮","C评分理由"],header)
for i,row in enumerate(case_rows,1):
    detail.write_row(i,0,[
        row["id"],row["scenario"],row["expected"],
        *row["A_raw_documents"],
        " / ".join(row["B_first_run_business_model"]),
        row["B_first_run_business_model_reason"],
        " / ".join(row["C_root_planned_business_model"]),
        row["C_root_planned_business_model_reason"],
    ],normal)

answers=wb.add_worksheet("162条模型回答")
answers.freeze_panes(1,3)
answers.set_default_row(100)
answers.autofilter(0,0,len(reviews),6)
answers.set_column("A:A",30);answers.set_column("B:B",10);answers.set_column("C:C",12)
answers.set_column("D:D",12);answers.set_column("E:E",96);answers.set_column("F:F",42);answers.set_column("G:G",68)
answers.write_row(0,0,["条件","轮次","编号","评分","模型回答","依据标签","逐项复核理由"],header)
i=1
for condition,label in CONDITIONS:
    run_map=RESULT["conditions"][condition]
    for run_name, result in run_map.items():
        answer_by_id={x["id"]:x for x in result["answers"]}
        for case in REF["cases"]:
            cid=case["id"]
            score=SCORE_ROWS[condition][cid][int(run_name[-1])-1]
            refs="、".join(answer_by_id[cid]["evidence_refs"])
            answers.write_row(i,0,[
                label,run_name,cid,score,answer_by_id[cid]["answer"],refs,
                review(condition,run_name,cid)["reason"]
            ],normal)
            answers.write(i,3,score,status_fmt[score])
            i+=1
wb.close()

def row(cells):
    return "| " + " | ".join(str(x).replace("|","／").replace("\n"," ") for x in cells) + " |\n"
report = "# OpenProject 业务理解三组对照实验\n\n"
report += "## 实验设置\n\n"
report += "固定前一轮冻结的 18 个业务场景及参考答案，使用 GLM-5.3、low effort、同一问法。每组重复三次，每次单独回答全部 18 题，并提供依据标签。三个输入条件分别为原始手册、首轮默认分组产出的 concepts/rules、第二轮主控自主分工产出的 concepts/rules。原始手册与此前业务理解评测使用相同的五份材料范围。全部 9 次调用均完成，且返回了完整的 18 题答案。\n\n"
report += "运行答案保存在 [原始结果](ablation_results.json)，评分和依据保存在 [评分数据](ablation_evaluation.json)，逐题 Excel 见 [三组对照评分](三组对照评分.xlsx)。可复现调用的脚本为 [ablation_runner.py](ablation_runner.py)。\n\n"
report += "## 汇总结果\n\n"
report += "每个格子的数值为 **完整 / 部分 / 遗漏 / 相反**，每组累计 54 个回答。\n\n"
report += row(["输入条件","第 1 次","第 2 次","第 3 次","三次合计","三次完整率"])
report += row(["---","---","---","---","---","---"])
for condition,label in CONDITIONS:
    m=metrics[condition]
    runs=[m[f"run_{n}"] for n in range(1,4)]
    aggregate=m["合计"]
    report += row([
        label,
        *[" / ".join(str(r[x]) for x in LABELS) for r in runs],
        " / ".join(str(aggregate[x]) for x in LABELS),
        f"{aggregate['完整率']:.1%}",
    ])
report += "\n"
report += "按每次回答计算，各主题 6 题的平均完整数如下。\n\n"
report += row(["输入条件","工时与进度","日期与排期","会议流转"])
report += row(["---","---","---","---"])
for condition,label in CONDITIONS:
    tm=theme_metrics[condition]
    report += row([label,*[f"{tm[t]['完整']} / 6 完整" for t in ("工时与进度","日期与排期","会议流转")]])
report += "\n"
report += "## 逐题对照\n\n"
report += row(["题号","业务主题","A 原文三次","B 首轮图谱三次","C 主控图谱三次"])
report += row(["---","---","---","---","---"])
for case in REF["cases"]:
    cid=case["id"]
    report += row([
        cid,{"P":"工时与进度","D":"日期与排期","M":"会议流转"}[cid[0]],
        " / ".join(SCORE_ROWS["A_raw_documents"][cid]),
        " / ".join(SCORE_ROWS["B_first_run_business_model"][cid]),
        " / ".join(SCORE_ROWS["C_root_planned_business_model"][cid]),
    ])
report += "\n"
report += "## 结论\n\n"
for condition,label in CONDITIONS:
    m = metrics[condition]
    scores = "、".join(str(m[r]["完整"]) for r in RUN_IDS)
    report += f"- {label}三次完整作答数为 {scores}，平均 {m['合计']['完整']/3:g}/18。三次得分标签相同的场景有 {consistency[condition]}/18 项。\n"
report += "\n每份业务模型只生成一次，重复的是阅读同一份材料。不同输入的差距只描述这两份产物。本批评分保存在[逐条复核记录](ablation_reviews.json)，按输入、题目、回答和引用校验。后续研究见[归因分析](归因分析.md)。\n\n"
report += "## 适用范围与限制\n\n"
report += "本实验比较的是 GLM-5.3 对手册问答的能力。B/C 输入来自两份既有提取结果，本轮没有工作流版对照组。A 组使用了明示场景来引导检索，不能代表自主发现。参考答案由本次整理，尚未由独立业务专家复核。没有连接或操作 OpenProject，也没有评估越权检测闭环。C 组 M03 的两次回答额外声称复制后的会议状态可以更改，所引材料只支持副本默认处于 open，该附加说法单独列入复核。\n"
(OUT / "三组对照实验.md").write_text(report, encoding="utf-8")
print(json.dumps({c:metrics[c] for c,_ in CONDITIONS}, ensure_ascii=False))
print("stable labels", consistency)
print("wrote", OUT / "ablation_evaluation.json", book_path, OUT / "三组对照实验.md")

