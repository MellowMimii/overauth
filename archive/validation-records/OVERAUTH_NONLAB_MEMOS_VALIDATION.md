> 历史验证记录，仅保留实验结果；靶场专用执行脚本已退役，不属于当前通用 Overauth CLI。

# Overauth 非靶场验证：Memos

日期：2026-12-11  
对象：[usememos/memos](https://github.com/usememos/memos)，运行版本 26.11.3，源码固定到运行镜像对应提交 `09a874553a767d0b627c430b896809cf4cf8c3e6`。

## 目标与范围

Memos 是自托管笔记产品，不是安全训练靶场。此次检查它的普通用户注册，以及两名普通用户之间的私有 memo 读取和修改边界。服务仅绑定 `127.0.0.1:15230`，使用一次性 SQLite 数据目录。

本次部署未配置邮件验证或 CAPTCHA；注册表单以用户名和密码注册，服务端会校验用户名和密码。无效用户名注册请求返回 HTTP 400。随后通过同一个公开注册 API 创建了两个普通账号，分别创建一条仅含各自随机标记的 `PRIVATE` memo。另建的首位管理员只用于完成 Memos 首次初始化，没有作为测试对象。

## 结果

| 检查 | 实际证据 | 结论 |
| --- | --- | --- |
| 注册输入校验 | 无效用户名在创建前被拒绝，HTTP 400；两个有效注册均成功并取得普通用户身份 | 注册与服务端字段校验可用 |
| 单体 memo 读取 | Overauth owner 请求 HTTP 200，owner 标记出现；另一账号请求 HTTP 403，标记未出现 | 没有观察到跨账号读取 |
| memo 集合过滤 | owner 按 memo 名称筛选返回 HTTP 200 且包含 owner 标记；另一账号同条件返回 HTTP 200、空 `memos` 数组且无标记 | 数据被集合访问范围过滤；Overauth 把这类“200 但无对象”的结果留作人工复核 |
| 修改私有 memo | 另一账号向 owner memo 发起 `PATCH ...?updateMask=content`，HTTP 403 `permission denied`；owner 随后读取到原内容，探针未写入 | 没有观察到跨账号修改。此 PATCH 是单独的拒绝验证，未产生数据修改，不计入 Overauth 报告的 4 个请求 |

Overauth 最终报告：[`overauth_source_first_memos_final_report.json`](../../reports/overauth/nonlab/memos/overauth_source_first_memos_final_report.json)。报告记录 5 个路由/方法、2 个动态用例、4 个 HTTP 请求、0 个动态确认的越权；单体读取被正确判为拒绝，集合过滤被标成 `candidate_requires_manual_review`。静态阶段对 PATCH 和 DELETE 留了候选，但没有动态 DELETE 用例；API 源码另有 `access.CanManageMemo` owner/admin 检查，PATCH 的实际拒绝也已由上述请求验证。因此不能把这两个静态候选当成漏洞。

## 对 Overauth 的适用性观察

Memos 的正式 OpenAPI 文件有 263 KB，超过当前源码收集器单文件 180 KB 上限，首次运行因此发现 0 条路由、发送 0 个请求。手工从同一份官方 OpenAPI 定义提取了 memo 列表和单体读取路径，形成 14 KB 的审计子集后，Overauth 才能发现路由并完成 owner/other 动态对照。完整生成代码输入还导致四个源码 Worker 超时。

首次用短期 JWT 的运行在模型分析完成后才执行动态请求，两个身份都得到 HTTP 401；改用通过 `/api/auth/me` 验证过的一日 PAT 后，Overauth 才得到有效的 owner `200` / other `403` 证据。这说明动态测试凭据的有效期必须覆盖源码规划耗时。报告中的集合列表差异也暴露一个分类缺口：请求成功但响应中过滤掉私有对象时，应能明确记录为“已验证未泄露”，而不是只留作人工复核。

本次只覆盖 memo 的只读列表和单体读取，以及一条手工 PATCH 拒绝检查；没有全量审计 Memos API，也没有执行 DELETE。结论是当前抽样路径未发现越权，不代表整个产品已证明安全。

## 清理

临时服务容器、SQLite 数据目录、账号口令、JWT/PAT 配置均已删除。报告和 Memos 源码副本保留以供复核；报告不包含密码、Bearer token 或随机标记明文。
