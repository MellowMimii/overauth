> 历史验证记录，仅保留实验结果；靶场专用执行脚本已退役，不属于当前通用 Overauth CLI。

# Overauth 跨靶场验证记录

## 验证目的

检查“先读源码，再由源码边界生成动态测试”的 Overauth 路径，能否在不同应用栈中实际完成 owner 与另一身份的对象级访问对照。动态确认要求执行器收到两种身份对同一对象的响应，并在配置的唯一数据标记上得到证据；HTTP 200 本身不算确认。

这轮没有访问 flag、积分榜或答案接口。动态探测只读；注册账号、创建对象等准备数据仅发生在一次性本机靶场中，结束后已删除测试配置并关闭靶场容器及数据库卷。

## 实际运行结果

| 靶场 | 源码范围与盘点 | Overauth 动态结果 | 适用性 |
| --- | --- | --- | --- |
| [VAmPI](https://github.com/erev0s/VAmPI) | Flask + OpenAPI 3；盘点 14 条路由 | 2 个计划、2 个执行、4 个 HTTP 请求；确认 1 个 BOLA。`GET /books/v1/{book_title}` 中 owner 与 other 都得到 200，唯一书籍标记同时出现且响应相同。另一条用户查询为 404/404，未算漏洞。 | 很适合快速检查 API BOLA；标记字段提供清晰的动态证据。项目本身明确包含 BOLA，适合验证闭环，不是无提示盲测集。 |
| [OWASP crAPI](https://github.com/OWASP/crAPI) | Java 服务源码 + OpenAPI；报告记录 55 条路由项，其中 OpenAPI 确定性盘点 44 个方法路由 | 2 个计划、2 个执行、4 个 HTTP 请求；确认 1 个 BOLA：`GET /identity/api/v2/vehicle/{vehicleId}/location`。owner 与 other 均为 200，唯一 owner 标记同时出现且响应相同。另一个 video 路由因传入 vehicle ID 得到 400/400，属于无效探针，不算发现。 | 适合测试多服务 API 和 OpenAPI 与实现源码的组合。该轮只验证了两个用例，不代表覆盖全部 API。报告生成后又加入了资源类型匹配拒绝逻辑，尚未对 crAPI 全流程重跑。 |
| [OWASP NodeGoat](https://github.com/OWASP/NodeGoat) | Express + MongoDB；限定扫描 7 个 JS 文件，排除 tutorial 路由；模型在此范围发现 21 条路由和 8 个静态候选 | 1 个计划并执行，4 个 HTTP 请求；确认 1 个 BOLA：`GET /allocations/:userId`。owner 与 other 对同一 ID 都得到 200，owner 数据标记同时出现，归一化响应相同。 | 适合检查非 OpenAPI 的服务端渲染应用、会话登录和 JS 源码分析。路由源码含教学性修复注释，因此这不是完全无提示的盲测；确认仍来自真实跨账号 HTTP 响应。 |
| [OWASP Juice Shop](https://github.com/juice-shop/juice-shop) | Node.js/Express + TypeScript；限定扫描 4 个 TS 文件；模型在此范围发现 33 条路由和 24 个静态候选 | 注册并登录 3 个临时账号。2 个计划、2 个执行、4 个 HTTP 请求；同一个 `GET /rest/basket/:id` BOLA 分别由 other 和 third 账号复验，两次均为 200，标记存在且响应与 owner 相同。是 1 个问题的两次验证，不是 2 个独立漏洞。 | 注册页有邮箱格式、密码长度、重复密码、安全问题和答案的前端字段校验；注册流程调用用户创建与安全答案两个 API。它没有邮箱 OTP。跨账号读取后靶场自动将 Basket Access 挑战标记为已解锁；没有访问积分榜或 flag 接口。临时 SQLite 数据库、日志和凭据配置随后删除。 |

如果“带校验”指注册表单字段校验，Juice Shop 符合；其[注册组件](https://github.com/juice-shop/juice-shop/blob/master/frontend/src/app/register/register.component.ts)定义邮箱、密码、重复密码和安全问题校验。本次按该组件的有效字段及两步 API 流程创建了 3 个账号。如果指注册前必须验证邮箱 OTP，crAPI 更符合；前一轮本机测试已通过 MailHog OTP 注册并验证两组账号。[crAPI 官方仓库](https://github.com/OWASP/crAPI)

运行报告：

- [VAmPI 报告](../../reports/overauth/labs/overauth_source_first_vampi_report.json)
- [crAPI 报告](../../reports/overauth/labs/overauth_source_first_crapi_report.json)
- [NodeGoat 报告](../../reports/overauth/labs/overauth_source_first_nodegoat_report.json)
- [Juice Shop 报告](../../reports/overauth/labs/overauth_source_first_juice_shop_report.json)

报告中的测试邮箱、账号凭据和唯一标记已脱敏；本机临时配置已删除。NodeGoat 官方 Dockerfile 的 Node 12 镜像拉取停滞，因此本次使用已缓存的 Node 20 镜像启动同一份应用源码；Juice Shop 使用本机 Node 22，监听地址限定为回环接口。两个服务都已关闭；Juice Shop 的账号数据库和测试日志也已删除。NodeGoat 的 21 条路由和 Juice Shop 的 33 条路由都只覆盖所选源码，不是全应用盘点。

## 当前结论

四个项目都实际跑通了“源码范围 → 临时动态 Worker → 本地执行 → owner/other 响应证据 → Root 结论”的闭环，并各确认了一个对象级越权；Juice Shop 又用第三个独立账号重复验证了同一个问题。它验证了工具能把源码信息变成可执行的跨身份测试，而不只是产生静态候选。

这不等于靶场全量覆盖，也不能据此声称工具已经普遍适用于所有自有应用。每份报告都只执行少量高优先级测试；认证流程、对象准备、唯一标记、业务前置条件和纳入的源码目录仍影响发现率。crAPI 的错误类型探针和 VAmPI 的不存在用户名探针都显示，规划器还需要更严格地把对象类型、字段语义和路径参数绑定起来。

本轮末尾的本地检查通过：Python 编译通过；路由变量规范化和 vehicle/video 类型不匹配拒绝的 helper 检查通过。后两项 helper 修正没有通过完整靶场重跑验证，因此不能把它们描述为已端到端证实。

Juice Shop 将自身定位为训练应用并跟踪挑战进度，见[OWASP 项目页](https://owasp.org/projects/juice-shop)。

## 后续候选

- OWASP WebGoat 可用于补充 Java/Spring 场景；它是明确按安全课程组织的教学应用，应用源码与课程内容需要分开，避免把教学提示算成工具能力。[官方仓库](https://github.com/WebGoat/WebGoat)

WebGoat 是候选而非本轮已测靶场。更贴近真实自有代码的下一步，是选取一个没有挑战提示的内部示例应用，准备两个测试账号、一个 owner 私有对象和一个只在该对象响应里出现的随机标记，再检查工具是否能从实现本身推导并执行授权对照。
