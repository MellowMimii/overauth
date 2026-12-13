# OpenProject 历史结果复核 · 2026-12-12

**跨项目工时汇总涉及 1 项，已确认 0 项，待复核 1 项。** 两份原始报告中的同一现象合并记录为 OP-20261212-01。

**观察记录**　两次记录都描述了同一现象。子工单工时改变后，父工单汇总工时随之改变。两份记录均报告相关字段已恢复。

**原判定假设**　原报告把用户无权直接编辑父工单，解释为系统也不得自动重算该工单的汇总工时。

**复核依据**　官方文档说明系统会自动汇总父子工单的工时。现有材料没有证明跨项目时禁止这种自动汇总，无法据此认定用户获得了直接编辑权限。撤回原先的确证结论，也不据此认定所有跨项目行为都符合预期。参见 [OpenProject 工时汇总说明](https://www.openproject.org/docs/user-guide/time-and-costs/progress-tracking/#hierarchy-totals)。

## 多 Agent 参与的三次运行

| 运行 | 临时 worker | 超时 | 已执行 | worker 生成 | 程序回退 | 覆盖规则补齐 | 临时脚本补写 | 来源不明 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 大范围只读 | 12 | 4 | 24 | 10 | 4 | 10 | 0 | 0 |
| 角色矩阵 | 2 | 0 | 6 | 5 | 0 | 0 | 1 | 0 |
| 跨项目复测 | 2 | 1 | 1 | 0 | 0 | 0 | 1 | 0 |

大范围运行中，worker 生成的用例占已执行用例的 **10/24（41.7%）**。该比例只衡量用例来源。账号准备、数据构造和范围选择均有外部参与，无法据此计算端到端自主完成率。

角色矩阵中有 3 条正常授权，3 条按预期被拒绝。跨项目复测的写入 worker 超时，脚本补写了最终执行的用例。先前的单独观察仅用作复核材料。三轮范围重叠，不累加覆盖数。

按同一轮的 `case_id` 关联执行记录和 worker 回执。对这批历史数据，worker 回执里未标记错误或回退的用例归入 worker 生成。重复、冲突或缺失的来源计入未知。

## 大范围只读运行的分母

按 endpoint_id 有 351 条记录，按 HTTP 方法和路径原文去重后有 349 组。下表统一按 endpoint_id 计数。

| 源码记录分类 | 盘点 | 已分配 | 已执行 | 对照有效 | 执行数 / 分配数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 静态候选 | 22 | 22 | 1 | 1 | 1/22（4.5%） |
| 需人工复核 | 279 | 19 | 19 | 18 | 19/19（100.0%） |
| 静态未发现问题 | 50 | 4 | 4 | 4 | 4/4（100.0%） |
| 合计 | 351 | 45 | 24 | 23 | 24/45（53.3%） |

已执行的 24 条均为只读用例。原回执中 23 条被拒绝，1 条无法判定。执行过一条用例只说明该记录有回执，不能说明全部业务场景已覆盖。有效对照也不保证原判定假设成立。

## 与工作流版的比较

这组记录缺少相同项目版本、数据快照、范围和预算下的工作流版对照。其他项目上的历史对照不能回答本轮谁更好。

## 数据来源与复算

在工作区根目录运行 `python reports/review/publish.py` 可重建本页和 [汇总 JSON](summary.json)。脚本仅核对五份本地归档的 SHA-256 并统计回执。复核意见和对照限制来自 [清单](manifest.json)，属于对历史记录的解释。原始报告保留原始标签，修改输入后脚本会停止，避免将旧意见套用到新数据。

- [openproject_full_api_glm53_retest_20261211.json](../overauth/nonlab/openproject_full_api_glm53_retest_20261211.json)
- [openproject_dynamic_coverage_closure_glm53_20261212.json](../overauth/nonlab/openproject_dynamic_coverage_closure_glm53_20261212.json)
- [openproject_role_matrix_multiagent_glm53_20261212.json](../overauth/nonlab/openproject_role_matrix_multiagent_glm53_20261212.json)
- [openproject_cross_project_ancestor_probe_20261212.json](../overauth/nonlab/openproject_cross_project_ancestor_probe_20261212.json)
- [openproject_cross_project_multiagent_glm53_20261212.json](../overauth/nonlab/openproject_cross_project_multiagent_glm53_20261212.json)
