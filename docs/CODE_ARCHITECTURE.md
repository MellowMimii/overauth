# Overauth 代码架构

本文说明当前工作区中 Overauth 的代码组织、一次审计的执行顺序，以及“主 Agent + 临时 worker”在代码里的实际含义。

## 总体结构

Overauth 是一个 Python CLI 工具。Claude Code Skill 是交互入口；审计逻辑和 HTTP 执行逻辑在可独立调用的 CLI 核心中。

```mermaid
flowchart TD
    A[CLI 或 Claude Code Skill] --> B[run 流程编排]
    B --> C[加载配置和源码]
    C --> D[业务语义 Root 动态分组]
    D --> E[临时业务分析 worker]
    E --> F[Root 独立复核并补漏]
    F --> F2[跨 worker Root 裁决与临时核实读者]
    F2 --> G[带引用与业务细节的语义图]
    G --> H[源码 Root 规划任务]
    H --> I[临时源码分析 worker]
    I --> J[源码证据和路由清单]
    J --> K[动态测试 Root 规划]
    K --> L[临时测试 worker]
    L --> M[本地 HTTP 执行器]
    M --> N[Root 证据汇总]
    N --> O[报告与覆盖台账]
```

## 文件职责

| 文件 | 职责 |
| --- | --- |
| `src/overauth/cli.py` | 定义 `audit`、`init-config`、`review-queue`、`review-history` 命令和命令行参数。 |
| `src/overauth/engine.py` | 只做端到端编排：`run()` 串联各阶段并写报告；同时 re-export 各阶段模块的公开名称，保持旧的 `overauth.engine` 导入路径可用。 |
| `src/overauth/model.py` | 结构化模型适配器：Claude CLI、Ollama 和 OpenAI-compatible 三种后端，含瞬态错误重试和截断后加大预算重试。 |
| `src/overauth/sources.py` | 源码和项目文档读取、include/exclude/脱敏、单元切块，以及确定性的 Python 装饰器与 OpenAPI 路由盘点。 |
| `src/overauth/static_analysis.py` | 源码 Root 规划临时分析 worker，聚合带原文行号的授权边界。 |
| `src/overauth/planning.py` | 动态测试规划：Root 分配临时测试 worker，校验接口、身份、对象引用和写入/清理条件。 |
| `src/overauth/target.py` | 本地 HTTP 执行器 `HttpTarget`：会话、登录、CSRF、请求范围与预算控制。 |
| `src/overauth/execution.py` | 按序执行用例（owner 基线→测试→回读→清理）并按本地权限预期给出机器标签。 |
| `src/overauth/reconcile.py` | 分批 Root 裁决：把执行回执与静态结论对齐成报告发现，批级失败退回确定性结果。 |
| `src/overauth/business_model/` | 业务语义图包：`extract.py` 编排抽取，`claims.py` 引文校验与文档任务，`reconciliation.py` 跨 worker 裁决，`schemas.py` 结构定义，`context.py` 规划上下文。 |
| `src/overauth/permissions.py` | 匹配配置中的权限预期与观测结果，供审计和离线判分共用。 |
| `src/overauth/reporting.py` | 从报告构造路由覆盖台账、待复核队列和跨报告复核历史。 |
| `src/overauth/storage.py` | 安全写入配置和报告文件，设置私有权限并防止意外覆盖或跟随符号链接。 |
| `src/overauth/config.example.json` | `init-config` 输出的配置模板。 |
| `examples/overauth.config.example.json` | 仓库中的可编辑配置示例，与包内模板保持一致。 |
| `.claude/skills/overauth/SKILL.md` | Claude Code 中的交互指导：确认范围、准备配置、运行 CLI、解释报告。 |
| `pyproject.toml` | Python 包元数据、安装配置和 `overauth` 命令入口。 |

各阶段模块互相只经显式 import 依赖，方向为 model/sources 在底层，static_analysis、planning、execution、reconcile 在上层，engine 在最顶层装配。`business_model` 包对外只暴露 `extract_business_model` 和 `planning_context`。



## 一次审计的执行顺序

1. **CLI 解析参数。** `cli.main()` 校验子命令参数；`audit` 最终调用 `engine.run()`。
2. **本地准备输入。** 引擎加载账号、对象、marker 等配置；读取源码及第一方 Markdown、RST、TXT、AsciiDoc 文档，并应用 include/exclude、大小限制和脱敏规则。账号配置不发送给模型。
3. **构建业务语义图。** Root 查看源码分组和模块分布，为当前项目临时安排 worker。worker 抽取角色、资源、动作、归属/租户关系、字段、计算结果、例外和状态流转。每个 worker 结束后，Root 会重新读取原始任务源码，逐条复核结论并补充有来源依据的缺漏；本地再校验所有引用、合并重复项并把相互矛盾的有据规则标为冲突。复核错误会把业务模型状态降为 `partial`，并在回执中保留未复核数量。该图随本次审计写入报告，不依赖预先维护的权限台账。
4. **跨 worker 裁决。** worker 按源码结构分工，同一业务关系常出现在多个任务里。本地按主客体聚类找出跨任务规则组后，Root 逐组裁决：`merge`（同一条规则，合并证据与来源任务）、`distinct`（不同条件或后果，各自保留）、`conflict`（有据规则相互矛盾，双方保留并记入 conflicts）或 `needs_source_check`（派临时核实读者重读引文附近原文）。裁决只认 claim 编号；混合 `claim_kind` 的合并请求会被本地拒绝。核实读者只收到引文附近行，结论必须带逐字短引，否则按 `unclear` 处理；`unsupported` 的规则降级为 `needs_review`，不再进入规划上下文。没有有效裁决的组先触发一次补判，仍无结果则保留为 `pending_groups` 并透传给动态规划阶段，不会静默丢弃。单任务运行不产生跨 worker 组，此阶段不发起任何模型调用。报告中的 `reconciliation` 记录每组裁决、核实回执与待决组。
5. **源码分析。** 源码 Root 根据代码单元组织分析任务，并把业务语义图作为线索。worker 输出路由、授权边界、源码引用和静态判断；引用会与本地源码逐行校验。Python 路由装饰器和 OpenAPI 路由会由确定性解析器补充。
6. **动态测试规划。** Root 根据静态结果、关联业务概念/规则、Root 复核出的源码缺口和本地测试身份/对象配置安排临时测试 worker。规划输入包含精确引用行及其附近原文，避免只传摘要而丢失计算和例外语义。按接口筛选业务上下文时，主客体或规则名命中接口的实体（对象类型、路径名词，含单复数归一）优先于仅按词面重合匹配，避免仅因措辞不同而漏掉关键归属规则。每个用例保留关联业务概念、规则和未决问题 ID。业务语义只帮助找有意义的跨身份场景，不作为权限期望或漏洞结论；worker 返回结构化 HTTP 请求计划后，引擎校验接口、身份、对象引用和写入/清理条件。
7. **本地执行。** `HttpTarget` 使用本地配置登录并发送请求。它限制目标 origin、源码路由和请求预算，不自动跟随重定向；写入默认关闭。
8. **按执行证据判定。** 执行器根据观察记录与配置的权限预期给出机器标签。关联对象的字段变化与直接编辑权限属于不同事实。自动汇总也可能产生同样的变化，因此报告里的确证标签可能高估证据强度。
9. **动态结果分批裁决。** 只有拿到执行回执且未被本地权限判分覆盖的接口才进入 Root 裁决；这些接口按每批 10 个拆分，各批只收到自己的接口、用例和回执，并行调用互不阻塞。某批模型调用失败时，该批退回执行器已证明的结果（`_evidence_bound_reconciliation`），其余批次保留 Root 判定，一次失败不再拖垮整份报告。所有判定仍受本地钳制：`dynamically_confirmed` 必须有对应回执中的确证用例，`blocked` 必须有有效 owner 对照下的拒绝，引用的 case 编号必须真实存在且属于该接口。已由本地权限预期判分的接口始终走确定性汇总，不发起模型调用。
10. **报告。** 已有本地权限判定的记录由本地逻辑汇总，不能将 Root 参与汇总视作一次独立复核。报告写入后附带业务语义图、覆盖台账和复核队列。

## 业务语义图的证据边界

- `source_behavior` 表示源码当前执行的检查；`documented_intent` 表示项目文档写明的规则。两者分别保留，避免把现状误作预期。冲突标记目前按主体、关系、对象、动作、条件完全一致而结果相反来生成。
- `model_inference` 不进入动态规划的规则列表；有行引用且带验证问题的推断会单列为待验证假设。无有效行引用的内容和 `unknown` 不会成为权限期望。
- 跨 worker 裁决只处理有据规则，且 `merge` 只允许合并相同 `claim_kind` 的规则。核实读者的 `unsupported` 判定把规则降级为 `needs_review` 而不是删除，原始回执保留在 `reconciliation.verification_receipts` 中。`pending_groups` 是仍未消解的开放问题，不是漏洞结论。
- Root 标为 `needs_review` 或 `not_reviewed` 的有据规则不会直接作为已核验业务规则传给规划器；有动态问题的规则会降为待验证假设。Root 补充的规则须先通过本地原文引用校验。
- Root 复核得到的 `root_review_findings` 是带行号的测试问题，不是漏洞判定；规划阶段可以据此补测边界值，但最终仍由 HTTP 观察和权限预期决定。
- 动态结果仍由本地 HTTP 观察和显式配置的 `permission_expectations` 判定。没有配置可判定的预期时，测试只能给出候选或人工复核结果。
- 业务图不是长期事实库。它随报告保存，下一次审计会从当次源码和文档重新构建，减少旧台账和当前代码漂移。
- 目前文档读取限于 Markdown、RST、TXT 和 AsciiDoc；PDF、DOCX、数据库数据和运行态配置尚未纳入这个阶段。

[历史报告复核](../reports/review/README.md) 独立于审计命令。`reports/review/accounting.py` 负责核对归档摘要、关联用例来源和计算各类分母。`manifest.json` 保存复核意见与依据。`publish.py` 生成聚合数据和阅读版，不改写原始记录。

写入用例的请求顺序是：

```text
owner GET 基线 →（关联对象 owner GET 基线）→ 测试身份写入 →（关联对象 owner GET 回读）→ owner GET 回读 → 清理 →（关联对象 owner GET 清理复核）
```

若 owner 基线无效，引擎会停止该用例，不发测试身份的写请求。PUT/PATCH 清理会将测试请求改动的所有数据字段恢复为配置的 `original_values`。遇到乐观锁或版本字段时，清理请求可以使用 `{{verify:lockVersion}}` 一类占位符，从 owner 回读响应中取最新值；引擎会先确认基线中有该字段，写入后再用回读值执行清理。关联对象字段在清理后仍须与写入前相同。创建对象后的 DELETE 清理必须由唯一探针定位并显式启用。

## “主 Agent + 临时 worker”的实际含义

- Root 是引擎中的调度流程和对应的模型调用，负责分配任务、检查结果并做最终证据汇总。
- worker 是运行时生成的结构化模型任务。名称、分组和数量由当前源码与待测接口决定，没有固定的“读接口 Agent”或“写接口 Agent”。
- worker 不是长驻进程，也没有自己的浏览器、shell 或独立 HTTP 工具权限。模型产出计划；本地 Python 执行器负责所有目标请求和证据判定。
- 当前源码分析 worker 由 `static_analysis()` 顺序调用；动态规划 worker 由线程池并发调用；HTTP 测试用例依序执行，以便保留基线、写入、回读和清理顺序。
- 模型适配器支持 Claude CLI、Ollama 和 OpenAI-compatible API。Claude CLI 调用关闭工具权限；其他后端只请求结构化模型输出。

因此，“多 Agent”在当前实现中指由 Root 控制的运行时任务分解和模型调用，而不是多个独立自治的 Agent 服务。

## 请求范围和证据边界

- 目标必须是 HTTP(S) origin；非 loopback 主机需要显式 `--allow-host`。
- 动态请求必须匹配源码分析得出的路由。路径参数必须使用本地配置占位符，不能由模型随意编造 ID。
- 登录和 CSRF 预检也计入请求预算；重定向不会被自动请求。
- 响应正文默认不写进报告。`--include-response-excerpts` 是显式选项，因为片段可能包含应用数据。
- 报告和初始化配置以 `0600` 权限创建；已有报告默认拒绝覆盖，需显式 `--force`。
- 未配置读取 marker 时，成功响应只能列为人工复核候选，不能报告为已确认越权。

## 主要代码入口

- CLI 命令：`src/overauth/cli.py` 的 `main()`。
- 全局流程：`src/overauth/engine.py` 的 `run()`。
- 业务语义构建：`src/overauth/business_model.py` 的 `extract_business_model()`。
- 静态分析：`static_analysis()`。
- 动态规划：`plan_dynamic_tests()`。
- HTTP 目标与会话：`HttpTarget`。
- 请求执行和判定：`execute_cases()`。
- 报告覆盖和复核：`src/overauth/reporting.py`。

