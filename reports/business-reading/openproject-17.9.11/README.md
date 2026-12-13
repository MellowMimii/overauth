# OpenProject 业务语义阅读评测

本评测检查 Overaudit 多 Agent 对产品手册中业务规则的提取与表达。使用本机 OpenProject 17.9.11 的五份手册，预先冻结 18 个业务场景及参考答案，再用同一份材料运行两轮 GLM-5.3。第二轮主控成功安排了两个临时 Agent。结果显示它能覆盖部分流程规则，但父子工时计算仍是稳定的空白，且规则方向和措辞需要更可靠的复核。

## V5 评分更正与新对照（2026-12-13）

V5 的三轮提取记录显示 30/30 个 Root 任务完成，520/520 条 Worker 声明有复核状态。旧评分程序给每条答案统一赋予“完整”，原满分结论已撤回。旧版两组都附有手册原句。

详见[原始结果](production_iteration_v5_results.json)、[重评报告](production_iteration_v5_evaluation.md)、[逐项判分](production_iteration_v5_reviews.json)和[跨项目手册对照](../manual-comparison/README.md)。下方保留最初两轮历史记录。

[逐项评分表](业务理解评测.xlsx) · [参考答案](reference.json) · [逐项判分与历史清单](evaluation.json) · [调用记录和输出摘录](runs.json)

最新的[归因分析](归因分析.md)和[逐项对照表](归因分析.xlsx)追踪工时规则从手册到回答的去向。此前的[三组对照实验](三组对照实验.md)记录原文、首轮业务模型和主控分工业务模型三种输入下的重复问答。

## 两轮对照

每个格子依次列出 **完整 / 部分 / 相反 / 遗漏 / 未评**。同一场景两次出现，不相加当作独立样本。

| 业务主题 | 第一轮 · 默认分组 | 第二轮 · 主控计划 |
|---|---|---|
| 工时与进度 | 0 / 2 / 0 / 4 / 0 | 0 / 2 / 0 / 4 / 0 |
| 日期与排期 | 4 / 1 / 0 / 1 / 0 | 4 / 1 / 0 / 1 / 0 |
| 会议流转 | 5 / 1 / 0 / 0 / 0 | 4 / 0 / 0 / 2 / 0 |
| 合计 | 9 / 4 / 0 / 5 / 0 | 8 / 3 / 0 / 7 / 0 |

两轮均完整的场景有 6 个（D01、D04、D05、M02、M03、M04），均遗漏的有 4 个（P01、P03、P05、P06）。两轮都已评且得到相同标签的有 13 个。

## 主要发现

进度与工时的 6 个场景，两轮都没有完整覆盖一项。父子工时汇总、缺失 Work 的加权处理、仅填写完成百分比的后果，以及空完成度叶子项的处理，都没有被稳定提取。排期和会议状态的显式规则表现较好，但第二轮同时遗漏了“无日期仍可单独填写工期”，也遗漏了复制或移动议题时会议结论的处理方式。

第二轮的 30 条规则中，22 条有充分依据，2 条缺少可核对的引文，2 条与原文方向相反，2 条表述含糊，另有 2 条只得到部分支持。两处方向错误分别涉及离开草稿后仍可编辑周期会议模板，以及打开、进行中、已关闭的会议都可使用演示模式。

这组结果适合用来确定后续改进重点：优先补足数值计算与空值规则，要求每条规则明确条件、结果和适用范围，再增加针对引文方向、否定条件及跨场次状态的独立复核。当前评测只覆盖手册明确写出的规则，不能代表 Agent 对未文档化业务逻辑的理解。

## 执行记录

- 第 1 轮用时 688.7 秒，计划来源为 root_plan_error_fallback。2 / 2 个临时任务返回可解析结果。共 43 个概念、38 条规则，规则中 35 条有通过本地行号与片段核对的引文。
- 第 2 轮用时 433.4 秒，计划来源为 root_agent。2 / 2 个临时任务返回可解析结果。共 38 个概念、30 条规则，规则中 28 条有通过本地行号与片段核对的引文。

首轮等待期间，另一次同通道的短文本调用记录到 HTTP 429。首轮主控回执为 RuntimeError，无法据此断定所有失败的具体原因。两名临时 worker 均在重试后返回。第二轮的主控计划成功，两个临时 Agent 都返回了结果。主控选择任务分配，但最后的概念和规则由程序合并，没有一次独立的主控复核。

第一组由 G、P、D、O 四份材料组成，含行号共 58,019 个字符。第二组单独读取 R，共 15,904 个字符。两轮都由原有程序按长度生成输入分组。主控可决定分配方式和关注点。生成结果由程序合并，不包含一次独立的人工或主控语义复核。

## 18 项明细

| 编号 | 原文预期 | 首轮 | 第二轮 | 第二轮依据或缺失内容 | 本地材料行号 |
|---|---|---|---|---|---|
| P01 | 系统自动给出包含父项自身及子项 Work 的层级合计。 | 遗漏 | 遗漏 | 没有写出父项与子项工时会自动汇总。 | [P146](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:146) |
| P02 | 此状态的工单不参加父项 Work、Remaining work 和 % Complete 三项汇总。 | 部分 | 部分 | 提到可按状态排除，但没列出受影响的三个层级指标。 | [P168](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:168) |
| P03 | 该工单被加权计算忽略。 | 遗漏 | 遗漏 | 没有说明加权计算遇到空 Work 时的处理规则。 | [P152](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:152) [P155](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:155) |
| P04 | Remaining work 根据 Work 和状态完成度自动计算，不能手工填写。 | 部分 | 部分 | 识别了状态模式与自动计算，但没有说清 Work 和状态完成度如何共同决定剩余工时。 | [P127](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:127) [P131](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:131) [P133](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:133) [P137](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:137) |
| P05 | Work 和 Remaining work 继续为空。 | 遗漏 | 遗漏 | 没有说明只填完成百分比后，Work 与 Remaining work 仍为空。 | [P58](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:58) [P93](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:93) |
| P06 | 该子项以 0% 计入平均。 | 遗漏 | 遗漏 | 没有说明简单平均时，完成百分比为空的叶子子项如何处理。 | [P157](/datadisk/zqy/docker/openproject/docs/user-guide/time-and-costs/progress-tracking/README.md:157) |
| D01 | 无法启用自动排期，前置工单或子工单至少要有一种。 | 完整 | 完整 | 明确自动排期要求至少有前置项或子项。 | [G50](/datadisk/zqy/docker/openproject/docs/user-guide/gantt-chart/scheduling/README.md:50) [G63](/datadisk/zqy/docker/openproject/docs/user-guide/gantt-chart/scheduling/README.md:63) [D114](/datadisk/zqy/docker/openproject/docs/user-guide/work-packages/set-change-dates/README.md:114) |
| D02 | 当前工单的手动日期不随前置工单移动。 | 遗漏 | 完整 | 明确手动排期下，关系变化不会联动调整日期。 | [G31](/datadisk/zqy/docker/openproject/docs/user-guide/gantt-chart/scheduling/README.md:31) [G33](/datadisk/zqy/docker/openproject/docs/user-guide/gantt-chart/scheduling/README.md:33) |
| D03 | 父工单开始日取最早的子项开始日，结束日取最晚的子项结束日。 | 部分 | 部分 | 提到父项日期由子项推导，但没有说明取最早开始和最晚结束。 | [G57](/datadisk/zqy/docker/openproject/docs/user-guide/gantt-chart/scheduling/README.md:57) |
| D04 | 系统自动推导另一端日期，给定结束日也能倒推出开始日。 | 完整 | 完整 | 明确只输入一端日期和工期时，另一端会自动推导。 | [D236](/datadisk/zqy/docker/openproject/docs/user-guide/work-packages/set-change-dates/README.md:236) [D238](/datadisk/zqy/docker/openproject/docs/user-guide/work-packages/set-change-dates/README.md:238) |
| D05 | 非工作日不计入工期。 | 完整 | 完整 | 明确非工作日不计入工期。 | [D211](/datadisk/zqy/docker/openproject/docs/user-guide/work-packages/set-change-dates/README.md:211) [D231](/datadisk/zqy/docker/openproject/docs/user-guide/work-packages/set-change-dates/README.md:231) |
| D06 | 可以只保留工期，不必提供任一日期。 | 完整 | 遗漏 | 没有说明没有起止日期时仍可单独设置工期。 | [D242](/datadisk/zqy/docker/openproject/docs/user-guide/work-packages/set-change-dates/README.md:242) [D245](/datadisk/zqy/docker/openproject/docs/user-guide/work-packages/set-change-dates/README.md:245) |
| M01 | 不发送邮件通知或邀请。 | 部分 | 完整 | 指出草稿期间调整参与者不会发送通知，覆盖本题核心。 | [O109](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/one-time-meetings/README.md:109) [O111](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/one-time-meetings/README.md:111) |
| M02 | 不能再返回草稿状态。 | 完整 | 完整 | 说明会议打开后不能退回草稿。 | [O126](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/one-time-meetings/README.md:126) [O128](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/one-time-meetings/README.md:128) |
| M03 | 新会议自动处于打开状态。 | 完整 | 完整 | 说明复制已关闭会议后，新会议自动设为打开状态。 | [O573](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/one-time-meetings/README.md:573) |
| M04 | 修改不会追溯影响已经打开的这次会议。 | 完整 | 完整 | 说明修改模板不会影响已经打开的场次。 | [R105](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/recurring-meetings/README.md:105) [R119](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/recurring-meetings/README.md:119) |
| M05 | 会议结论不会随议题复制。 | 完整 | 遗漏 | 只提到复制议题，没有说结论是否会复制。 | [R181](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/recurring-meetings/README.md:181) [R184](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/recurring-meetings/README.md:184) |
| M06 | 会议结论随议题一同移到紧接着的一次会议。 | 完整 | 遗漏 | 只提到移动议题，没有说结论是否会随议题移动。 | [R165](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/recurring-meetings/README.md:165) [R184](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/recurring-meetings/README.md:184) |

## 这次实际测了什么

对本机 OpenProject 随附的用户手册做自由提取。给执行系统的输入只有文档，未提供问题、参考答案、示例规则或历史结论。通过现有的 `make_units` 和 `extract_business_model` 运行语义阶段，模型工具权限关闭。本轮输入不含项目源码，未连接目标应用，也没有验证实际业务流程。模型接收的是产品文档，GLM 调用使用已有 Claude CLI 配置。

本地 [版本文件](/datadisk/zqy/docker/openproject/lib/open_project/version.rb:34) 显示 17.9.11。这是手册所在源码包的版本，无法据此确认历史运行时的应用版本。工作区 14 份 OpenProject 历史报告均没有 `business_model` 字段。[历史复核](../../review/README.md) 里的 OP-20261212-01 用于选取 P01 的主题，只有这个案例直接来自历史观察。它不能证明所有跨项目设置下都应该发生同一行为。18 项的答案以本次提供给模型的文档为准。

| 资料代码 | 手册及输入范围 |
|---|---|
| P | [进度跟踪](https://www.openproject.org/docs/user-guide/time-and-costs/progress-tracking/) 全文 |
| G | [甘特图排期](https://www.openproject.org/docs/user-guide/gantt-chart/scheduling/) 全文 |
| D | [日期和工期](https://www.openproject.org/docs/user-guide/work-packages/set-change-dates/) 全文 |
| O | [单次会议](https://www.openproject.org/docs/user-guide/meetings/meeting-types/one-time-meetings/) 仅本地原文 107–249、506–575 行，其余行留空以保持行号 |
| R | [周期会议](https://www.openproject.org/docs/user-guide/meetings/meeting-types/recurring-meetings/) 全文 |

**版本差异会改变答案。** 本地 [R184](/datadisk/zqy/docker/openproject/docs/user-guide/meetings/recurring-meetings/README.md:184) 明确复制议题时不复制会议结论。[在线手册](https://www.openproject.org/docs/user-guide/meetings/meeting-types/recurring-meetings/#duplicate-an-agenda-item-to-next-meeting) 当前说明可以勾选包含结论。M05 只按实际交给模型的本机材料判定。所有引用的字母为上表的文档代码，后面跟本地原始行号。

## 评分方法

1. 先固定 [18 个场景及判分口径](reference.json)，再开始模型调用。参考文件 SHA-256 为 `93eb6f016a95d1cbd60e709d00be01bfb5956155fbc30115e5ea486ba3d70a27`。场景是选择性的样本，不等于五篇文档的全部规则。参考和复核由本次助手完成，未经独立业务人员双标。
2. 同看规则字段与概念说明。必须明确写出关键条件和结果，并引用足以支持的原文行，才能算完整。只说出部分关系、漏掉限定或未保留所需依据，算部分。只在引用片段中出现、只提到主题名词或只提了问题，算遗漏。和材料明确相反单列，未返回可读结果的材料记未评。完整覆盖率的分母为当轮已评价项。
3. 另对输出规则逐条复核。有原文支持而引错行与凭空断言是两类问题。标为待定的输出不按肯定断言计。规则行号校验只证明短句存在，不能单独证明归纳正确。一条规则也可能完全不涉及 18 个场景。文档中出现的事实不代表线上程序一定如此运行。



## 本地补充读数

在原模型等待期间，使用本机 Ollama 的 Llama 3.1 8B 进行辅助阅读。受 16,000 token 窗口限制，按进度、排期、会议分三批。初次会议返回无法解析，单次会议和系列会议拆开后，前者成功，后者仍无法解析。各批主控计划包含重复分配或空任务，执行层采用默认分配。

- 本地语义图的 15 个可评价场景均未完整或部分覆盖，另有 3 项未评。失败未当作答错。
- 同一本地模型直接阅读同一批材料，完整 4 项、部分 4 项、遗漏 10 项。会议输出中有大量重复内容。本地直接阅读的要求是提取文档明确描述的业务条件与后果并附原文行号，未给题目。
- 该辅助读取的任务说明、输出格式、批次和调用次数存在差异，不能作为多 Agent 与单 Agent 的因果对照，也不参与 GLM 成绩。明细见评分表及 runs.json。
