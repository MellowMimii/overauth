"""Publish aggregate Markdown and JSON from an archived snapshot, offline."""

import json
import os
from tempfile import NamedTemporaryFile

from accounting import HERE, load_archive, summarize


def fraction(n, d):
    return f"{n}/{d}（{n / d:.1%}）" if d else "无分母"


def render(data):
    review = data["review"]
    scopes = data["broad_scope"]
    total = scopes["total"]
    broad = data["runs"]["broad"]
    by_worker = fraction(broad["origins"]["worker"], broad["executed"])
    reviewed = data["reviewed_items"]
    lines = [
        "# OpenProject 历史结果复核 · 2026-12-12",
        "",
        f"**跨项目工时汇总涉及 {reviewed['total']} 项，已确认 {reviewed['confirmed']} 项，"
        f"待复核 {reviewed['needs_review']} 项。** 两份原始报告中的同一现象合并记录为 {review['id']}。",
        "",
        f"**观察记录**　{review['observation']}",
        "",
        f"**原判定假设**　{review['assumption']}",
        "",
        f"**复核依据**　{review['rationale']}参见 [OpenProject 工时汇总说明]({review['reference']})。",
        "",
        "## 多 Agent 参与的三次运行",
        "",
        "| 运行 | 临时 worker | 超时 | 已执行 | worker 生成 | 程序回退 | 覆盖规则补齐 | 临时脚本补写 | 来源不明 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, title in [("broad", "大范围只读"), ("matrix", "角色矩阵"), ("followup", "跨项目复测")]:
        run = data["runs"][key]
        counts = run["origins"]
        lines.append(f"| {title} | {run['workers']} | {run['timeouts']} | {run['executed']} | "
                     f"{counts['worker']} | {counts['fallback']} | {counts['supplement']} | "
                     f"{counts['script']} | {counts['unknown']} |")
    lines.extend([
        "",
        f"大范围运行中，worker 生成的用例占已执行用例的 **{by_worker}**。该比例只衡量用例来源。"
        "账号准备、数据构造和范围选择均有外部参与，无法据此计算端到端自主完成率。",
        "",
        f"角色矩阵中有 {data['matrix_outcomes']['authorized_access']} 条正常授权，"
        f"{data['matrix_outcomes']['blocked_by_target']} 条按预期被拒绝。"
        "跨项目复测的写入 worker 超时，脚本补写了最终执行的用例。先前的单独观察仅用作复核材料。三轮范围重叠，不累加覆盖数。",
        "",
        "按同一轮的 `case_id` 关联执行记录和 worker 回执。对这批历史数据，worker 回执里未标记错误或回退的用例归入 worker 生成。重复、冲突或缺失的来源计入未知。",
        "",
        "## 大范围只读运行的分母",
        "",
        f"按 endpoint_id 有 {total['inventory']} 条记录，按 HTTP 方法和路径原文去重后有 "
        f"{data['distinct_method_paths']} 组。下表统一按 endpoint_id 计数。",
        "",
        "| 源码记录分类 | 盘点 | 已分配 | 已执行 | 对照有效 | 执行数 / 分配数 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for key, label in [("candidate", "静态候选"), ("manual_review", "需人工复核"),
                       ("no_finding", "静态未发现问题"), ("total", "合计")]:
        s = scopes[key]
        lines.append(f"| {label} | {s['inventory']} | {s['assigned']} | {s['executed']} | "
                     f"{s['valid_baseline']} | {fraction(s['executed'], s['assigned'])} |")
    lines.extend([
        "",
        f"已执行的 {data['broad_kinds']['read']} 条均为只读用例。原回执中 "
        f"{data['broad_outcomes']['blocked_by_target']} 条被拒绝，"
        f"{data['broad_outcomes']['inconclusive']} 条无法判定。执行过一条用例只说明该记录有回执，"
        "不能说明全部业务场景已覆盖。有效对照也不保证原判定假设成立。",
        "",
        "## 与工作流版的比较",
        "",
        data["comparison"]["reason"],
        "",
        "## 数据来源与复算",
        "",
        "在工作区根目录运行 `python reports/review/publish.py` 可重建本页和 [汇总 JSON](summary.json)。"
        "脚本仅核对五份本地归档的 SHA-256 并统计回执。复核意见和对照限制来自 [清单](manifest.json)，"
        "属于对历史记录的解释。原始报告保留原始标签，修改输入后脚本会停止，避免将旧意见套用到新数据。",
        "",
    ])
    for entry in data["inputs"].values():
        name = entry["name"]
        lines.append(f"- [{name}](../overauth/nonlab/{name})")
    return "\n".join(lines) + "\n"


def publish(name, content):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=HERE, delete=False) as stream:
        stream.write(content)
    os.replace(stream.name, HERE / name)


if __name__ == "__main__":
    summary = summarize(*load_archive())
    document = render(summary)
    publish("summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    publish("README.md", document)
