# 历史运行报告索引

此目录包含先前 AuthZLab、LogicLab 和开源项目验证产生的报告。它们是历史证据，不是当前通用工具的默认结果，也不代表通用项目的覆盖率。

早期使用的顶层报告别名已集中到 `reports/legacy-links/`；报告正文保存在本目录的分类文件夹中。

## AuthZLab

`reports/authzlab/` 保存全量结果、工作流对照、五例基准和定向重跑报告。

- [全量 Multi-Agent 报告](authzlab/authzlab_full_multiagent_report.json)
- [早期 Multi-Agent 五例报告](authzlab/authzlab_multiagent_benchmark_final.json)
- [工作流五例报告](authzlab/authzlab_workflow_benchmark_final.json)

## Logic Lab Security

`reports/logiclab/` 保存盲测、多轮 GLM 5.3 和完整范围报告。

- [盲测报告](logiclab/logiclab_multiagent_blind_report.json)
- [GLM 5.3 全量报告](logiclab/logiclab_multiagent_glm53_full_report.json)
- [GLM 5.3 第三轮 scoped 报告](logiclab/logiclab_multiagent_glm53_scoped_pass3.json)

## Overauth 源码优先验证

- `reports/overauth/labs/`：VAmPI、crAPI、NodeGoat、Juice Shop 和靶场版 Logic Lab 的运行报告。
- `reports/overauth/nonlab/memos/`：Memos 的最终运行报告及前两次诊断报告。
- `reports/overauth/`：先前源码优先运行的历史输出；当前 CLI 默认将报告写入运行目录的 `overauth-report.json`。

### OpenProject 归档与更正

请先看 [2026-12-12 复核结论](review/README.md) 和 [汇总 JSON](review/summary.json)。以下 JSON 是当时的原始输出，保留了工具给出的标签。跨项目工时汇总的两份记录对应同一事项，复核后列为**待复核**，已撤回先前的越权确证结论。

大范围只读运行执行了 45 条分配记录中的 24 条。其中静态候选有 22 条，只有 1 条进入执行。24 条用例中，10 条由 worker 生成，4 条来自程序回退，10 条来自覆盖规则补齐。

- [隔离账号六格角色矩阵](overauth/nonlab/openproject_role_matrix_multiagent_glm53_20261212.json) 中 5 条由 worker 生成，1 条由临时脚本补写。六项均符合配置预期，工单标题已恢复。
- [跨项目复测原始记录](overauth/nonlab/openproject_cross_project_multiagent_glm53_20261212.json) 中负责写用例的 worker 超时，实际执行用例由临时脚本补写。
- [跨项目首次观察记录](overauth/nonlab/openproject_cross_project_ancestor_probe_20261212.json) 记载了汇总字段变化和恢复情况。
- [Root + 临时 worker 的动态覆盖报告](overauth/nonlab/openproject_dynamic_coverage_closure_glm53_20261212.json)。
- [定向 PATCH 权限复测](overauth/nonlab/openproject_write_patch_probe_glm53_20261212.json)。
- [版本字段回滚写入正向控制](overauth/nonlab/overauth_write_cleanup_control_20261212.json)。
- [越权读取正向控制](overauth/nonlab/positive_control_glm53_20261212.json)。

这些报告含本地权限与对象证据，文件权限为 `0600`。动态覆盖报告中的静态候选未确证项仍需结合缺失的角色和对象夹具复核。

完整测试范围和限制见 [跨靶场验证记录](../archive/validation-records/OVERAUTH_LAB_VALIDATION.md) 与 [Memos 非靶场验证记录](../archive/validation-records/OVERAUTH_NONLAB_MEMOS_VALIDATION.md)。

## Vikunja 权限验收

[本地功能验收记录](overauth/nonlab/vikunja/acceptance.json) 包含邮箱注册和项目共享前后的可见性。两份权限配置与对应的观察文件放在同一目录，可用 `score-observations` 重算。此次使用固定功能用例。
