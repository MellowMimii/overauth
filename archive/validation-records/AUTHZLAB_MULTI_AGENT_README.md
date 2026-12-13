> 历史验证记录，仅保留实验结果；靶场专用执行脚本和合并工具已删除，不属于当前通用 Overauth CLI。

# AuthZLab 上的 Root-led Overauth Multi-Agent

当时使用 `overauth_authzlab.py` 和 `overauth_authzlab_full.py` 执行靶场扫描；这两个适配器及报告合并脚本现已删除。全量结果仍见 [AuthZLab Multi-Agent 全量报告](../../reports/authzlab/authzlab_full_multiagent_report.json)。

## 当时的全量运行命令（现已不可用）

需要 Python 3.10 以上、Node.js、npm，以及本机 Ollama 的 `llama3.1:8b`。

```bash
cd validation/targets/authzlab
npm ci
npm run server
```

另开终端，在仓库根目录运行：

```bash
python -B overauth_authzlab_full.py --output reports/authzlab/authzlab_full_multiagent_report.json
```

扫描器从本地 AuthZLab 注册表枚举 lab 和源码模块。`--category <slug>` 与 `--max-modules N` 仅用于调试子集；正式全量报告应不带这两个选项。

## Agent 调度与证据边界

- 每个源码模块由 Root Agent 规划一个临时 worker 任务。worker 只提取带源码位置的控制流事实；Root 再为模块内每个 lab 给出源码结论。worker 名称与任务按模块动态生成，不依赖固定的 Agent 角色集合。
- 另一个临时测试规划 Agent 为复杂路由生成最小 HTTP 序列。执行器按工厂源码中的 fetch helper 绑定读、写、删除路由的实时 seed ID；对嵌套对象、GraphQL、多账号缓存和 race 场景按源码关系补齐请求步骤。报告用 `plan_source` 区分模型计划和 Root 的关系绑定/场景适配。
- 静态输入会移除 AuthZLab 的描述、提示、解法和注释；动态测试规划明确使用靶场作者提供的 solution fixture 作为测试 oracle。动态 flag 或完成态是靶场基准证据，不代表盲测 Agent 自己发现了 payload。
- 每个执行过的 lab 都记录请求、HTTP 状态、完成态和复位验证。全轮破坏性/状态型测试后运行 `npm run db:seed`；报告保留复位失败、未计划和未确认项，不把它们算作命中。

## 当前全量覆盖结果

本次枚举并处理 AuthZLab 注册表中的 **121/121** 个 lab、**18/18** 个源码模块。动态计划和 HTTP 序列覆盖 **121/121**，靶场完成判定确认 **121/121**；**121/121** 个实验室复位验证通过，最后一次数据库 reseed 成功。总报告逐例保留了请求、状态、每轮尝试历史和清理结果。

四个被模型输出截断的静态模块已单独重跑并合并。当前白盒静态结果是 18 个 candidate、79 个 no_finding、24 个 needs_manual_review；它与动态覆盖分开统计。最终 121 个 candidate 来自靶场完成判定，不应解读为静态 Agent 独立识别出了 121 个漏洞。

**动态验证使用 AuthZLab 自带的 solution fixture 作为本地 benchmark oracle。** 因此 121/121 表示 Root/临时测试规划器能在真实靶场中执行到完成条件，证明多 Agent 执行闭环可跑通；它不证明 Agent 在不知道 fixture 的盲测条件下自行发现了全部 payload。总报告中的 `dynamic_oracle_scope`、每例 `test_oracle` 与 `plan_source` 保留了这个边界。

报告合并命令示例：

```bash
python merge_authzlab_multiagent_reports.py \
  --base /path/to/initial-report.json \
  --round /path/to/retry-1.json \
  --round /path/to/retry-2.json \
  --extra-dynamic /path/to/last-targeted-results.json \
  --static-repair /path/to/api-bola-static-repair.json \
  --output reports/authzlab/authzlab_full_multiagent_report.json
```

需要重跑未确认项时，把上一份报告交给 `--retry-failed-from`，并让输出写到新文件；重复到报告里的 `not_confirmed` 和 `not_planned` 都为零。静态模块单独修复时使用 `--static-only --category api-bola`（其他受影响 slug 为 `bypass-techniques`、`property-level-authz`、`vertical-escalation`），再将修复报告交给合并工具。合并器会把每轮动态请求与清理历史保存在逐例 `attempt_history` 中。

完整 JSON 报告包括 Root 原始结论、临时 worker 收据、模型调用、逐 lab 静态 verdict、动态请求与 flag 证据、最终 Root reconciliation、cleanup 和数据库复位状态。最终候选可由源码分析或动态 flag 产生，`origin` 会标明来源。

## 早期五例对照

以下是旧入口对五个共用 `createReadIdorLab` 读接口样例的源码 A/B 测量，不代表全量扫描准确率：

| 模式 | Root/模型原始候选 | 最终候选 | 模型调用/接口 | 约耗时/接口 |
|---|---:|---:|---:|---:|
| Multi-Agent | 5/5 | 5/5 `candidate_origin=root_agent` | 5 | 23.6–27.8 秒 |
| 单次工作流 | 0/5 | 5/5 `candidate_origin=program_rule` | 1 | 3.9–8.0 秒 |

该对照显示 Multi-Agent 在这五例上让模型原始结论提出了候选；工作流模型本身五例都给出 `no_finding`，随后由确定性读工厂规则补成候选。最终检出率相同，Multi-Agent 使用更多调用和时间。五例共用同一读接口工厂，不能外推到其他授权类型。

旧入口的逐例文件：[Multi-Agent 五例报告](../../reports/authzlab/authzlab_multiagent_benchmark_final.json)、[工作流五例报告](../../reports/authzlab/authzlab_workflow_benchmark_final.json)。

## 测试靶场

AuthZLab 故意包含授权漏洞，只应在本地运行。其串行测试套件已通过 46 项：

```bash
cd validation/targets/authzlab
npx vitest run --pool=forks --maxWorkers=1 --minWorkers=1
```
