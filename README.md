# Overauth

Overauth 是一个通用的源码驱动授权审计工具：先从应用源码和 OpenAPI 中建立路由、对象及授权边界，再由主控按代码结构动态分配临时分析任务，最后用配置好的测试身份执行受限 HTTP 对照并按证据汇总结果。它没有 AuthZLab、LogicLab 或其他单一靶场的路由/答案适配器。

## 安装与使用

需要 Python 3.10 或更新版本。核心依赖 Python 标准库；模型后端需要对应的 CLI、服务或 API 凭据。

```bash
python -m pip install -e .
overauth --help
overauth init-config --output ./overauth.config.json
```

编辑配置，为测试环境填写至少两个账号及一个由其中一个账号拥有的测试对象。对象读取确证需要给该对象配置一个仅属于它、且会出现在响应中的唯一 `marker`；功能级路由可在 `route_markers` 中按 `GET /api/reports/{report_id}` 这样的键配置标记。没有 marker 时，成功响应只会作为人工复核候选。把配置限制为当前用户可读：

```bash
chmod 600 ./overauth.config.json
```

对本机服务做源码优先审计：

```bash
overauth audit \
  --source-root /path/to/your/application \
  --target-url http://127.0.0.1:8000 \
  --config ./overauth.config.json \
  --output ./artifacts/overauth-report.json
```

默认使用本机 Claude CLI 的配置模型；也可通过 `--model` 指定模型。工具还支持 Ollama，以及使用 `--api-base-url` 和 `--api-key-env` 配置的 OpenAI-compatible Chat Completions 服务。非 loopback 主机必须通过 `--allow-host your-staging.example` 明确授权。报告默认拒绝覆盖已有文件；确认要替换时显式传 `--force`。报告和初始化配置以当前用户可读写的权限创建。

## 执行方式

代码模块、主控与临时 worker 的职责和执行时序见[代码架构说明](docs/CODE_ARCHITECTURE.md)。端到端使用步骤见[源码优先审计说明](docs/OVERAUTH_SOURCE_FIRST.md)。

1. 源码盘点器读取选定的应用源码和 API 描述文件，抽取路由并压缩 OpenAPI 路由上下文；模型收到源码，不会收到账号密码、认证头、解析后的对象 ID 或配置的数据标记。
2. 主控根据代码单元和路由边界动态安排临时 worker。worker 从身份、对象读取、owner/tenant 检查和敏感写操作分析授权；任务角色和分组随项目变化。多个 worker 对同一业务关系给出重叠或矛盾结论时，主控按跨任务规则组裁决：合并同义规则并合并证据，保留有据分歧为冲突，有争议时派临时核实读者重读引文附近原文，仍未消解的组在报告中保留为待决，不静默丢弃。
3. 动态规划器基于源码结论和本地 actor/object 配置生成 owner 与其他身份的对照请求。缺少真实账号或对象配置时不会编造。
4. 本地执行器限制请求目标为源码盘点出的路由和配置的同一源；重定向不会被自动跟随，避免暗中请求未盘点接口。默认只启用读取；写入须在配置中显式打开。写用例按 owner 基线、测试身份写入、owner 回读、清理的顺序执行。源码显示会更新父项、祖先或关联对象时，执行器还会在写入前、写入后和清理后由 owner 读取这些对象，比较指定字段。PUT/PATCH 清理必须恢复测试改动的所有字段；创建对象后的 DELETE 清理须用唯一探针定位，并在配置中显式启用。
5. 报告中的确证标签表示执行器按本地权限预期给出的判定。关联对象的字段变化可能来自系统自动汇总，直接编辑权限的规则未必适用于自动计算。判断业务影响时应区分原始观察、配置假设和复核结论。详见 [OpenProject 历史结果更正](reports/review/README.md)。

响应正文片段默认不写入报告。确有需要时可传 `--include-response-excerpts`，但片段可能包含应用数据。清理未执行或失败会在每条写用例的 `cleanup` 结果中注明；没有可验证的安全清理方案时，工具会提示操作员处理。

Worker 是主控运行时创建的结构化模型任务，不是固定的 Agent 名单。相同执行核心可由 CLI、CI 或 Agent Skill 调用。

## 权限预期和离线判分

在测试配置中用 `permission_expectations` 描述当前共享设置或业务规格。每项包含 `actor`（测试账号别名）、`resource`（对象别名，纯功能权限使用空字符串）、`action`（方法加源码路由模板）、`expected`（`allow` 或 `deny`）和 `basis`（依据说明）。同一账号、对象和动作只写一项。改变授权时使用新的 `snapshot` 标识和对应配置。请在依据中使用非敏感文字，报告会保留它。

预期允许且访问成功记为 `authorized_access`。预期拒绝且查到受保护内容或写入回读证据，才进入确证统计。旧配置仍能运行，缺少对应规则时，已观测到的访问留作待复核。401、登录跳转和孤立的 404 保留为证据不足。

`score-observations` 可离线比较同一快照的权限预期和观察。输入可以是本版本带 `snapshot` 的审计报告，或者任意流程导出的 `snapshot` + `observations` JSON。标准观察每项按同样的账号、资源、动作填写 `observed`。取值为 `allowed`、`denied`、`unknown` 或 `not_run`。未覆盖的规则也出现在结果里。重复的键需要先核对，不能合并不同状态或不同语义的观察。

用已保存的 Vikunja 只读共享样本查看结果：

```bash
overauth score-observations reports/overauth/nonlab/vikunja/shared.policy.json reports/overauth/nonlab/vikunja/shared.evidence.json
```

## 覆盖台账与复核历史

新报告的 `coverage_ledger.endpoints` 逐接口列出规划状态、原因和用例的执行状态。`assigned_without_case` 表示已分派但未形成有效用例。`planning_reasons` 可以查看模型失败、用例被筛掉或配置缺失等原因。已生成的用例若因预算耗尽而未运行，会单独标为 `not_run`。

新报告中的 `review_queue.items` 列出配置缺失、未覆盖接口以及仍需复核的用例。每项提供原因、复核提示和 `source_refs`，其中的 JSON Pointer 指向原报告里的接口、用例或回执。对已有报告运行 `review-queue` 即可离线生成清单。

```bash
overauth review-queue ./audit-report.json --output ./review-queue.json
```

旧报告若把两次 `401` 或两次 `404` 记为拦截，清单会将其列为 `inconclusive`，原因是所有者对照无效。`recorded_status` 保留原回执状态。成功对照后的有效拦截会留在审计结果里。

人工确认几份报告中的用例属于同一项复核后，可以为它们指定一个稳定的复核 ID，并按运行顺序汇总已有结果。每个 `CASE_ID` 取自对应报告的 `exploration_graph.planned_cases`。

```bash
overauth review-history --review-id document-access-review \
  --attempt ./first-report.json FIRST_CASE_ID \
  --attempt ./second-report.json SECOND_CASE_ID \
  --output ./document-access-history.json
```

历史会保留每轮的原报告路径、报告文件的 SHA-256、用例 ID 和执行状态，仍需复核时也会保留原因。新增一轮后，可在原有参数后追加一项 `--attempt`，并写到新的历史文件。此命令只读取本地报告。

## 模型后端

- `--backend claude_cli`：调用本机 `claude` 命令；未指定 `--model` 时使用 CLI 配置的默认模型。
- `--backend ollama --ollama-url http://127.0.0.1:11434 --model MODEL`：调用 Ollama Chat API。
- `--backend openai_compatible --api-base-url URL --api-key-env ENV --model MODEL`：调用兼容 Chat Completions 与 JSON Schema 输出的服务。API key 只从环境变量读取。

例如：

```bash
# 由密钥管理器注入 OVERAUTH_API_KEY 后运行
overauth audit ... \
  --backend openai_compatible \
  --api-base-url https://api.example.com/v1 \
  --api-key-env OVERAUTH_API_KEY \
  --model your-model
```

## 配置和边界

- `examples/overauth.config.example.json` 是可编辑示例；`overauth init-config` 写出同一份模板。
- 源码会发送给所选模型服务。提交前应检查仓库内容，并用 `--exclude`、`--redact` 控制范围和脱敏。
- 运行时账号、密码、headers 和配置 marker 只由本地执行器读取；不要把真实凭据放进报告目录。
- 外部目标须明确授权。写入测试默认关闭；只在专用测试环境启用，并为数据提供恢复或清理方案。
- 源码目录中的符号链接会被跳过。报告已有文件不会被覆盖，除非使用 `--force`；报告和初始化配置按 `0600` 权限写入。
- 非 Python 框架、复杂登录流程、业务前置条件和动态生成路由需要准确的 OpenAPI、源码范围及本地测试配置。工具会保留未覆盖项，不会把它们报告为已验证。

## Agent Skill

仓库内的 [Overauth Skill](.claude/skills/overauth/SKILL.md) 指导主 Agent 检查授权范围、准备配置并调用此 CLI。Skill 是交互入口；源码分析、请求执行和证据判定仍由可复用的工具核心负责。

## 业务规则复核

任意业务制度、通知、会议纪要和案例文本可使用[多 Agent 业务复核命令](docs/BUSINESS_COLLABORATION.md)。主 Agent 从材料构建带出处的业务关系图，再根据问题动态安排临时读者核对条件、例外、版本和跨文档关系，并对分歧作出可追溯裁决。

在浏览器打开[业务规则台账](docs/business-rules.html)，用项目词典把不同业务用语关联到通用概念。可按项目导入、导出和复用规则结构。复用时保留来源编号和版本，目标项目的结论需重新填写。页面可离线使用，独立于命令行工具。[使用说明](docs/BUSINESS_RULES.md) 介绍如何导入[三个项目的示例](docs/business-rules-examples.json)。

## 历史验证资料

[OpenProject 离线复核](reports/review/README.md) 分别列出 worker 生成、程序回退、覆盖规则补齐与临时脚本补写的用例数。用 `python reports/review/publish.py` 可从本地历史记录重建这份汇总。

旧靶场适配脚本已从工作区删除；旧验证说明在 `archive/validation-records/`，下载的靶场和项目集中在 `validation/`，当前 CLI 不依赖它们。历史报告索引见 [reports/README.md](reports/README.md)，旧报告文件名的兼容链接集中在 `reports/legacy-links/`。

## 仓库目录

- `src/overauth/`：可安装的通用工具核心。
- `src/business_reading/` 提供通用业务材料建模、动态分工、证据核对和结果裁决。
- `tests/`：引擎、证据判定和报告功能测试。
- `examples/`：配置示例及旧名称兼容链接。
- `docs/`：架构、使用说明和 Strix、ARTEX 等调研材料。
- `reports/`：历史运行报告，不是当前工具的默认输出目录。
- `validation/`：下载的靶场和开源项目，仅用于历史验证。
- `archive/`：旧验证记录和兼容入口。
