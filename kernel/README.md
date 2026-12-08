# kernel · 编排内核（产品线的可复用骨架）

这套东西是从 `api-universe-demo` 里抽出来的**骨架**，不是又一个 demo。
demo 证明的是「1000 个接口、模型自己选、人管闸门、跑完自评」这条链路成立；
kernel 把这条链路里**能复用**的部分固化成四层边界，换企业、换模型、换前端都不用重写。

## 是什么 / 不是什么

是：契约格式 + 编排循环 + 人工闸门 + 统一轨迹。
不是：业务接口实现（那在 `runtime.py`，生产上换成真网关）、不是决策模型（Planner 由上层注入）、
不是画布前端（`ui.html` 只消费轨迹）。

## 四层边界

| 层 | 文件 | 负责 | 换它意味着 |
|---|---|---|---|
| 契约层 | `contracts.py` | 一个企业能力怎么被描述、校验、判风险 | 换一家企业 = 换一份 catalog.json |
| 编排层 | `core.py` | 过闸门 → 调执行器 → 记账 → 收尾校验 | 换编排策略 = 换 Planner |
| 观测层 | `trace.py` `view.py` | 统一轨迹 + 画布字段映射 | 换前端 = 只改 view.py |
| 适配层 | `adapters.py` | DemoWorld / HttpGateway / ToolBridge | 换执行环境 = 换一个 execute() |

## Trace · 唯一对外合同

```
trace_id goal mode model created_at elapsed_ms policy
steps[]   seq kind title summary at_ms
          kind ∈ route|retrieve|think|call|human|manual|final|error
          call 类必带 tool method path args http ok ms risk human
          edge = ok|fail|wait|run|end   ← 画布上的线就按这个画
stats     calls read write errors prompt_tokens out_tokens
world     收尾时的世界快照（复盘要用）
retro     {source: model|rule, done[], issues[], fixes[], todo[]}
```

三条纪律：**只追加不改写**（人工干预也是新增 step）；**每条 step 必须能落成一条边**；**缺值写 None，不用空串假装有值**。

## 用法

```python
import kernel
cat = kernel.contracts.load("catalog.json")
assert not kernel.contracts.validate(cat)

orch = (kernel.Orchestrator(cat, kernel.adapters.DemoWorld(runtime),
                            planner=MyPlanner(),           # 上层决定下一步
                            gate=kernel.Gate(asker=to_feishu_approval))
        .bind_snapshot(runtime.snapshot))
trace = orch.run("把 CLM-2026-1208 这笔报销核销掉")
view  = kernel.view.to_view(trace)          # 直接喂 ui.html
```

审批类会停在 `human` 边不动，等外部 `orch.resume(trace, approved=True)` 才落那一笔——**不代批是代码约束，不是提示词约束**。

自检：`python -m kernel.selftest`（34 项，不调模型，约 2 秒）。

## 服务壳（v0.2，已跑通真链路）

`python -m kernel.service`（默认 8010，`KP_PORT` 可改），四个接口：

| 接口 | 入参 | 返回 | 说明 |
|---|---|---|---|
| `POST /k/run` | `{goal, scenario?}` | `{trace_id}` | 起一条轨迹，后台跑 |
| `GET /k/trace/{id}` | — | `{status, trace, view, validate_errors}` | `view` 可直接喂画布 |
| `POST /k/approve` | `{trace_id, decision}` | `{trace_id, parent}` | 人点完，续跑成**新**轨迹 |
| `GET /k/traces?limit=` | — | 最近清单 | 审计用 |
| `GET /k/contracts?q=&risk=` | — | 能力发现 | 1000 条摘要 |

**为什么 approve 另起一条 trace**：原始轨迹是"人批之前"的事实，批完的续跑是另一段事实，用 `parent` 串起来。回写旧文件就等于篡改审计记录。

回归：`python -m kernel.test_service`（16 项，真调 4B，约 45s）。实测 `run → 停在 human（edge=wait）→ approve → 续跑出 final`，两条 trace 都落盘、都过合同校验。

## 参数格式 v2（输入格式必须写清，不能糊）

旧 catalog 的参数是模板填的：「`amount`，可留空按上下文推断」——这等于没写：模型不知道填什么、网关不知道验什么、出错也不知道谁错。

v2 每个字段必须有 `type / required / desc / example`，能约束就加 `pattern / format / enum / minimum / minLength`。
实测 1000 条：**必填字段 100% 有示例，spec 体检 0 问题**（`catalog_v2.json` 已生成）。

诚实边界：其中 **1379 个字段的示例是占位**（标 `placeholder: true`），比如 `VND-100001`——格式是真的，值要接入方换。不标出来才是骗人。

## 接入（把已有接口导进来，不是手抄）

```
POST /k/ingest {openapi: <OpenAPI3/Swagger2 doc>, prefix, owner, dry_run:true}
POST /k/ingest {form: {object, action, method, path, fields:[{name, type, required, description}]}}
POST /k/ingest {contracts: [...]}        已经整理好的一批
```

- `dry_run:true` 先体检不落盘；真导入写 `registry.json`，与种子 1000 条合并，id 冲突**以接入方为准**
- 风险自动判：路径含 `approve|authorize|signoff|review` → `approve` 且 `needs_human`；GET → `read`；其余 `write`
- 写操作自动补 `reason`（并设为必填），这是"写要有理由"的硬约束
- 抽不出的示例不编，落进 `spec_missing_example`，`audit` 里点名

样例已跑：一个 ERP 供应商系统的 3 条接口（读/写/审批）导入后审计零问题，目录 1000 → 1003。

## 模型网关（各种大模型都能配）

配置在 `models.json`，支持 `ollama / openai(任意兼容端点) / anthropic / gemini`，按**角色**绑定：

```json
{"providers": {"local-4b": {"kind":"ollama","base_url":"http://127.0.0.1:11435","model":"...","think":false}},
 "roles": {"planner":"local-4b","rank":"local-4b","retro":"local-4b"}}
```

- key **只写环境变量名**（`api_key_env`），不写明文——配置文件会被拷来拷去
- `GET /k/models` 看现状（key 打码）｜`POST /k/models {name,cfg}` 增改｜`POST /k/models {role,provider}` 绑角色｜`POST /k/models/test {name}` 试调
- 实测 `local-4b` 回「好」，4.7s（首次加载偏慢）；`think:false` 是必须的，4B 开思考会卡死
- 为什么按角色分：规划/打分/复盘对模型要求不同，散在 env 里就没法"A 阶段本地小模型、B 阶段云端大模型"，也没法证伪"换个模型是不是更好"
- **不按大小分**：池子里都是同等的后端，`roles` 只是「用途标签」（谁当前负责规划），不代表谁大谁小。默认跟着 `roles.planner` 走，一键切换

## 资产发现（从一个 IP 找到它上面的 API）

```
POST /k/discover {target: "127.0.0.1" | "192.168.1.0/24", ports?: "8000-8100,8443", max_hosts?: 16}
GET  /k/assets                                  已发现的资产（含抽到的路径）
POST /k/assets/from-har {har, host?}            从真实流量（HAR）反推路径模板
POST /k/assets/to-contracts {picks?, dry_run?}  把有证据的资产转成契约
GET  /openapi.json                              服务自描述（扫描器能发现我们自己）
```

**端口写范围，不写单点**：`ports` 接受 `8000-8100,8443`（逗号分段、`a-b` 闭区间、也接受数组）。单段上限 256 个端口，防空配置把整台机器扫穿。留空走常用端口集（HTTP 80/443/8000-8100、API 8080/8081/9000、DB 3306/5432、MQ 5672/9092、gRPC 50051 等）。

**路径怎么收集——四档证据，越靠前越可信**：

| 档 | 来源 | 拿到什么 | 能不能转契约 |
| --- | --- | --- | --- |
| L1 | `/openapi.json`、`/swagger.json`、`/v3/api-docs`、`/?wsdl`、`/graphql` | 路径 + 方法 + 参数 + 模型 | 能，最完整 |
| L2 | 首页 HTML 与同源 JS 里的字面路径（`fetch("/api/...")`、`"/api/v1/..."` 字符串） | **只有路径，没有方法** | **只登记为候选，不转**（不猜方法） |
| L4 | 真实流量 HAR（浏览器 DevTools / mitmproxy 导出） | 方法 + 状态码 + query 名 + 真实调用次数 | 能（`proto=traffic`） |
| L5 | 字典探测隐藏端点 | 授权渗透才做 | 默认关闭，本产品不做 |

L4 的价值在于它是**别人真跑过的请求**，不是猜的：`/k/trace/TRC-96A3535A28` 和 `/k/trace/TRC-01D494C821` 会被归成同一个模板 `/k/trace/{id}`（count=2）；纯数字段 → `{id}`、UUID → `{uuid}`、日期 → `{date}`、长 hex → `{hash}`。流量资产**不绑端口**（`port=0`），否则会覆盖同 host:port 的真实服务资产。

识别顺序是"先证据后猜测"：端口开放 → HTTP 通 → 有文档（JSON 带 `openapi/swagger` 键、WSDL XML、GraphQL introspection）→ 抓首页与 JS 抽字面路径 → 看 header/content-type 推断 → 都没有就 `unknown`，不猜。

**边界（写在代码里，不是写在免责声明里）**：只做 TCP connect，不发包构造、不做 SYN 半开；只拉公开文档与公开页面，不试凭据、不爆破；单机最多 `max_hosts` 台；串行探测；字典探测不做。仅限自有或已授权资产。

实测闭环（本机）：`ports="8000-8012,8443"` → 展开 14 个端口、耗时 9.7s；扫 `8010,8099` → 8010 识别 openapi（9 端点），8099 识别 web 并从内联脚本抽到 6 条字面路径（`/api/meta /api/reset /api/ask /api/last …`）；HAR 导入 4 条真实请求 → 归成 3 个模板 → 转 3 条契约，审计零问题。

**别把自家基础设施接口混进业务目录**：扫到带文档的中间件/后端（比如星期五自己的 8630 暴露 90 个接口）会全部导进接入目录，编排召回时它们就成了噪音。实测清掉 90 条后目录回到 1015 条、格式问题 0（自动导进来的必填字段如果没有 example，`spec.infer` 会补一个标了 `placeholder` 的占位示例，并如实计入统计）。


## 资产台账：导出 → 人工标注 → 导回成契约

扫描和 HAR 只能给出机器看得见的证据；"这条要不要接、叫什么、归谁、补哪个方法"是人的判断。所以资产梳理做成一张**可往返的 CSV**：

```
GET  /k/assets/ledger.csv              下载台账（UTF-8 BOM + CRLF，Excel 双击不乱码）
POST /k/assets/from-ledger {csv, dry_run?}   把标注过的台账导回，转成契约
```

一条端点一行，11 列：

| 只读（证据，导回时忽略） | 可编辑（人填） |
| --- | --- |
| 资产 `host:port`、主机、端口、证据 `openapi/traffic/js`、已知参数、样本 `200×2` | **方法**、**路径**、**是否接入**、负责人、备注 |

三条规矩写在代码里：

1. **稳定指纹**：主机 + 端口 + 方法 + 路径 → 契约 id 确定，同一份表重复导不重复建（`selftest` 有幂等断言）。
2. **证据列不可改**：来源、样本次数、状态码导回时一律忽略——手改证据不算数。
3. **默认值按证据**：有方法（文档/流量）默认 `y`；只有页面字面路径的默认 `n`，等人补方法才接。

人工还能**直接在表里加行**（扫描里没有的老系统，写 `主机/端口/方法/路径/是否接入=y` 就行），路径里的 `{id}` 会自动变成必填参数，写操作自动补 `reason`。

实测往返：扫 8010+8099 → 导出 18 行 → 给 8099 的 `/api/ask`、`/api/last`、`/api/reset` 补方法并标 `y`、再加一条扫描里没有的 `192.168.10.20:8080 POST /wms/inbound/create` → 导回 19 行、生成 16 条契约、格式问题 0；没标的 3 条字面路径被如实跳过（"没有方法，等人确认"）。

## 上线与下线（软删 + 可恢复）

演示里的 1000 条真上企业部署时，不可能全留着。下线做成**墓碑表**，不动原始目录，随时能撤：

```
POST /k/contracts/delete  {ids:[...]} | {prefix:"led_"} | {domain:"fin.expense"}
POST /k/contracts/restore 同上          撤回下线
GET  /k/health            → deleted 条数、registry_active 有效接入数
```

- 三种选法：精确 `ids`、按 id 前缀 `prefix`（`led_`、`disc_127001_`）、按域 `domain`（`fin.expense` 同时匹配 `domain=fin_expense` 与 id 前缀，写哪种都行）。
- 只写 `deleted.json`（`{"ids":[...]}`），**catalog.json / registry.json 一个字不动**，所以恢复是无损的。
- 编排召回读的是过滤后的目录，下线的契约当场消失，不会因为"还在文件里"被模型翻出来。
- 台账里也能下线：`是否接入` 填 `del` 即可，与注册共用同一张表、同一次导入。

实测：按 `fin.expense` 下线 88 条（目录 1018→930），恢复后 88 条全部回来、目录回 1018；单条删/恢复各 1 条；台账里把两行 `/api/ask` 标 `del`，两条都精确下线（方法列为空也能删——匹配靠域名前缀 + 路径，不猜 id）。

## 台账这块的一个反直觉设计

`是否接入` 的默认值**不按证据猜**：只有已经躺在目录里的才写 `y`（表示"当前已上线"），其余一律 `n`。理由很简单——台账是给人做判断用的，机器替人勾一次 `y`，导回时就会把扫到的 90 个自家接口全灌进业务目录（踩过：一次导入注册回来 11 条）。

所以规则是：**只有明确标 `y` 才注册，留空不算**。`selftest` 里有条断言专门盯着这个（"台账全是 del/n 时一条都不注册"）。

## 服务台（一个页面把三件事收在一处）

`http://127.0.0.1:8010/k/ui`：

- **资产发现**：填 IP/网段 + 端口（可写 `8000-8100,8443` 范围）→ 扫 → 资产表（地址/协议/**路径**/文档/端点/说明）→ 有证据的转契约，支持 dry_run 预览；没文档就贴 HAR 从真实流量反推
- **台账往返**：一键下载 CSV → Excel 里勾「是否接入」、补方法/负责人 → 导回成契约（见上一节）；`是否接入` 三值：`y` 注册 / `n` 跳过 / `del` 下线
- **下线与恢复**：目录表每行一个 `✕`；底部可按前缀 / 域批量下线，并一键撤回（只写墓碑表，不动物理目录）
- **接入接口**：协议下拉（REST/OpenAPI、字段表单、SOAP/WSDL、GraphQL、数据库/消息）+ 粘贴文档 → 体检或导入
- **模型池**：所有后端一表看清，缺 key 的环境变量直接标红，一键设为默认、一键试调

页面之间是真链接，不是说明文字：服务台右上角 `看画布 ↗` → 8099；画布页左下角 `服务台 · 扫资产 / 接接口 / 配模型 ↗` → 8010/k/ui；轨迹也能带 `#trace=TRC-xxx` 深链直接打开某一条。

页面是单文件 HTML，直接读这几组接口，没有额外构建步骤。

## 和「星期五」怎么接（三条路，按成本排序）

1. **只借观测层（半天）**：星期五现有执行吐 `trace` 结构（哪怕先手工拼），立刻获得画布 + 复盘 + 人工干预。
   不用碰 8630/8631 的检索链，风险最低，见效最快。建议先走这条。
2. **借编排层（1~2 周）**：星期五的路径库当契约目录（`ToolBridge` 适配），闸门接待办系统。
   星期五负责「懂人 + 记 + 选路」，内核负责「把路走成、走不通就停、走完自评」。两边职责清晰。
3. **整条换底座（不建议现在）**：把星期五的检索/记忆也搬进内核。它的记忆分层（L0~L4）比内核强，搬过来是退步。

判据：**星期五缺的从来不是"更聪明的编排"，是"可核对的结构化轨迹 + 人在环 + 失败可停"**。这三样正是 kernel 的成本最低的产出。

## 迭代路线

- v0.1 契约层冻结：catalog 格式 + 校验器 + 202 条 read-POST 的合法化（已完成）
- v0.2 内核成型：闸门/执行/记账/收尾校验 + Trace 合同 + 画布映射（本次）
- v0.3 Planner 抽离：把 agent.py 的 SOP/状态机收成一个可替换 Planner，附回归
- v0.4 人环服务化：闸门接飞书审批/钉钉待办，带超时与升级策略
- v0.5 补偿落地：契约里 `compensation` 字段目前只有数据没有执行器
- v1.0 身份与审计：谁批的、批的哪一版契约、能导出可核对的审计包

## 未解（如实记着，别当已解决）

1. **demo 的 runtime 不校验主键**：给错单号仍返回 200，闸门等于闸空气。生产网关必须挡，demo 保持现状只为演示连贯。
2. **Planner 未进内核**：`agent.py` 的决策逻辑仍散在外面，v0.3 才收。
3. **补偿只声明未执行**：`compensation` 字段无执行器，失败后靠人。
4. **token 计量留空**：`stats.prompt_tokens/out_tokens` 是占位，没真接。
5. **画布仍吃旧字段**：`view.py` 做了映射，但 ui.html 未全量切到 trace 结构，双结构短期并存。
6. **闸门默认不放行**：`asker` 为 None 时一律拒（符合"不代批"），但没有超时升级，会卡死等人。
7. **收尾口径写死成"审批核实 + 已通知"**：所以演示里会出现"结论说办完了、单据还是 draft"。目标是"核销"时这个闸门放行得太早。v0.3 要把收尾判据改成**按目标推导**，不是固定查那几个字段。
8. **1379 个占位示例**：格式写清了，值是占位的，接入时必须换成真值。`audit` 能数出来，但不会自动阻塞导入。
9. **接入器覆盖有限**：OpenAPI 常规写法可导；`allOf/oneOf/anyOf`、多文件 `$ref`、鉴权定义、分页约定都还没处理。
10. **模型网关无流式、无重试、无降级**：一次失败就返回错误，不会自动换后端；token 记账也还没接进 trace 的 `stats`。
11. **路径有了、方法还是没有**：私有 JSON API（如 8099）能抽到字面路径，但没有方法/参数，只能当候选；要真转契约得贴 HAR（有 method + status）或写字段表单。
12. **流量资产不绑端口**（`port=0`），是按 host 聚合的；同一 host 上两个服务的流量会混在一个资产里，要分开就用 `host` 参数分两次导。
13. **扫到自家基础设施会污染业务目录**：8630 那种后端一暴露就是 90 个接口全进接入目录，编排召回会被干扰；目前靠人工清理，还没做"发现来源分组 + 默认不参与召回"。
14. **gRPC 只能标候选**：没有做 reflection 探测，`50051/9090` 只标为 `grpc?`。
15. **扫描不做 IPv6、不做 UDP**，也没有指纹库（识别靠文档与 header，不靠版本特征）。
16. **台账里填的方法自动核不了**：系统只校验是不是合法 HTTP 动词、格式对不对，不真调一次确认这个路径收不收这个方法；要确认得手动跑一次或贴真实 HAR 覆盖它。

