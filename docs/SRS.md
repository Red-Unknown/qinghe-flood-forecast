# 青河流域洪水预报系统 软件需求规格说明（SRS）

版本 1.0 · 适用阶段：一期引擎率定 + 二期完整系统交付 · 全文事实以仓库内冻结资料为准

## 1. 引言

### 1.1 编写目的

本文档固定青河流域洪水预报系统的范围、角色、功能与非功能需求、外部接口契约、数据字典及设计权衡，作为实现、测试与验收的共同基准。需求描述中的“必须”对应验收门禁，“应该”对应期望行为但不单独设门禁。所有数值均来自实际配置、参数文件、实验产物与代码，未做乐观估计。

### 1.2 范围

系统覆盖虚构青河流域的新安江模型正向模拟、参数率定与检验、预报服务化与留痕审计。流域面积 2000 km²，出口为青河水文站，6 个雨量站（青岭 0.22、石林 0.18、溪口 0.15、龙潭 0.17、白沙 0.13、梅溪 0.15），泰森权重之和为 1.00；4 场历史洪水 event1～event4，每场 40 个时段，时段长 Δt = 6 h；event1～3 用于率定，event4 为检验场次，仅允许一次性盲评。部署形态是单机单进程 FastAPI + 单文件 SQLite，业务阈值警戒流量 500 m³/s、保证流量 900 m³/s。系统不提供高并发、分布式、微服务或异地容灾能力，也不承担真实防汛调度职责。

### 1.3 参考资料

- 《青河流域数据包-学生版/README.md》：流域设定、数据说明、模型结构与精度等级（SL 250—2000《水文情报预报规范》思路：甲级 DC ≥ 0.90，乙级 0.70～0.90，丙级 0.50～0.70）；
- 课程任务书与第 8 章软件工程应用案例要求；
- `configs/basin.yaml`、`configs/mechanics.yaml`、`configs/schemes/base.yaml`；
- `params/qinghe/initial.yaml`、`params/qinghe/calib-v1.yaml`（sha256 `23a2b1741985e0d6c8626b80ec839b2add0594eb31ea723c8d43797d23d97249`）；
- `docs/openapi.yaml`（OpenAPI 3.0.3）、`src/service/api_contract.md`、`src/repository/schema.sql`、`docs/OPS_MANUAL.md`；
- `figures/metrics.json`、`figures/sensitivity.csv`、`figures/equifinality.csv`。

## 2. 术语表

| 术语 | 含义 |
|---|---|
| 新安江模型 | 湿润地区概念性水文模型；本系统实现三层蒸散发、蓄满产流、三水源划分与汇流演算。 |
| 三层蒸散发 | 按上层 WU、下层 WL、深层 WD 分层供给蒸散发，参数 K、WUM、WLM、WDM、C。 |
| 张力水 | 土壤蓄水 W = WU + WL + WD，参与水量平衡；容量 WM = WUM + WLM + WDM。 |
| 自由水 | 蓄满产流进入自由水水库 S，容量 SM，再划分为三水源。 |
| 蓄满产流 | 以蓄水容量曲线 B 与不透水比 IM 计算产流 R 与产流面积比 FR。 |
| 三水源 | 地表 RS、壤中 RI、地下 RG；出流系数 KI、KG，消退系数 CS、CI、CG。 |
| 线性水库 | v2 地表汇流采用线性水库 CS，不是单位线；三水源均用线性水库汇流。 |
| 马斯京根 | 河道演算方法，参数 KE（传播时间 h）与 X（楔蓄权重）；系数满足 C0+C1+C2=1。 |
| U_CONV | 流量换算系数 F/(3.6·Δt) = 2000/(3.6×6) = 92.592592，单位 m³/s 每 mm/6h；数据包中的 92.6 为显示取整。 |
| DC | 确定性系数，1 − Σ(Qobs−Qsim)² / Σ(Qobs−Q̄obs)²；本项目硬门禁 DC ≥ 0.85。 |
| RMSE | 均方根误差，用于衡量过程线绝对偏差，单位 m³/s。 |
| 泰森权重 | 6 个雨量站对流域面雨量的加权系数；系统用 atol = 0.2 mm 交叉校验重算面雨量与给定列。 |
| 率定 | 仅用 event1～3 搜索 16 个参数，最小化 1−mean(DC1..3)+0.01·max(0,−min(DC))。 |
| 检验 | 用 event4 一次性盲评，禁止回调参数；结果 DC = 0.999053。 |
| 异参同效 | 不同参数组在样本内指标接近但物理含义不同；本项目两组样本内 DC 差 0.000009。 |
| quality_flag | 数据质检标记；0 为原始有效，1 为短时缺测插补成功（仅允许连续 ≤ 2 个时段）。 |
| 整场闭合 | 事件级对账：净雨总量 = 三水源出流总量 + 两端蓄水变化 + 截断，唯一允许的口径项是不透水面积产流 IM·ΣPE⁺。 |
| append-only | 只增不改不删；`raw_events` 与 `audit_log` 由 SQLite 触发器强制，UPDATE/DELETE 直接中止。 |
| 快照 | 一次预报固化的五件套：`input.csv`、`initial_state.json`、`manifest.json`、`result.json`、`signature.txt`。 |
| 重放 | 从快照登记重新读取输入与参数并计算，校验 `identical=true` 且 `max_abs_diff=0.0`。 |
| 签发 | 由 validator/admin 角色确认预报并生成 HMAC-SHA256 签名，写入审计日志。 |
| 方案 | 模型版本、参数版本、流域配置三元组；激活方案由 `active=1` 标识，切换无需重启。 |

## 3. 功能性需求

角色定义：值班预报员（创建预报、查看结果、提交数据）、值班长（签发、重放、审计）、系统管理员（方案管理）、定时任务（巡检 queued 预报）。

### 3.1 UC1 一键/定时预报

- **FR-UC1-01（必须）** 系统必须提供同步创建预报接口，`POST /api/v1/forecasts` 在 `mode=sync` 下完成计算并返回 HTTP 201 及完整结果；`mode=async` 必须返回 HTTP 202 与 `forecast_id`，状态为 `queued`。
- **FR-UC1-02（必须）** 预报必须按 6 h 时段长、40 步输入运行，且输入必须取自质控入库的 `events` 表；库中暂无该场次时才回退读取原始 CSV，并同样执行严格质控。面雨量由 6 站泰森权重加权得到，重算值与给定列偏差必须小于 atol = 0.2 mm，否则拒绝入库。
- **FR-UC1-03（必须）** 核心必须逐时段执行水量平衡断言：土壤库 `|(P−E−R_perm−W_over)−(W1−W0)−trunc_W| < 1e-6·max(P,1.0)`；自由水 `|R_perm−(RS+RI+RG)−(S1−S0)−trunc_S| < 1e-6·max(R_perm,1.0)`。截断合法但必须单独记录告警。
- **FR-UC1-04（必须）** 单场 40 步预报必须在单机上 2 秒内完成；结果包含 DC、RMSE、峰值误差、峰现时差与过程线；检验场次 event4 的 DC 必须 ≥ 0.85（实测 0.999053）。
- **FR-UC1-05（应该）** 定时任务每 300 秒巡检一次 `queued` 状态并补跑；重试覆盖同一 `forecast_id`，不生成重复编号。
- **FR-UC1-06（应该）** 预报结果超过 500 或 900 m³/s 时必须写入 `warnings` 与 `alerts` 表。
- **FR-UC1-07（必须）** 每场模拟结束时必须再执行一次整场闭合断言 `|Σ(P−E) − Σ(RS+RI+RG) − ΔW − ΔS + IM·ΣPE⁺ − Σtrunc_W − Σtrunc_S| < 1e-6·max(ΣP,1.0)`，并把各项写入 `SimulationResult.closure`。逐时段式与状态更新式同源，只能发现算式漂移；整场式用三水源实际出流对账，能发现状态未跨时段传递与账目错位。

### 3.2 UC2 签发预报

- **FR-UC2-01（必须）** `POST /api/v1/forecasts/{forecast_id}/issue` 必须校验角色属于 `{validator, admin}`，否则返回 HTTP 403；预报不存在返回 404；状态非 `success` 返回 400。
- **FR-UC2-02（必须）** 签发必须为快照生成 HMAC-SHA256 签名写入 `signature.txt`，并在 `snapshots` 表登记 `param_sha256` 与 `signature`。
- **FR-UC2-03（必须）** 每次签发必须向 `audit_log` 追加一条记录，含时间、角色、操作人、动作、目标编号、快照编号与签名；该表禁止修改与删除。
- **FR-UC2-04（应该）** 签发回执必须包含 `issue_id`、`published`、`snapshot_id` 与 `signature`；方案切换不得改变已签发快照的签名与重放结果。

### 3.3 UC3 留痕与重放

- **FR-UC3-01（必须）** 每次成功预报必须落盘五件套快照，目录为 `data/snapshots/<forecast_id>/`。
- **FR-UC3-02（必须）** `POST /api/v1/forecasts/{forecast_id}/replay` 必须返回 `identical=true` 且 `max_abs_diff=0.0`；否则判定快照与参数/登记不一致，禁止对外使用该预报。
- **FR-UC3-03（必须）** `raw_events` 与 `audit_log` 必须为 append-only，由数据库触发器强制。
- **FR-UC3-04（应该）** `GET /api/v1/forecasts/{forecast_id}/audit` 必须返回按时间排列的审计条目；`GET /result.json` 必须直接返回快照中的完整结果。

### 3.4 UC4 方案管理

- **FR-UC4-01（必须）** `GET /api/v1/schemes` 必须返回全部方案；`POST /api/v1/schemes` 必须保存模型版本、参数版本与流域配置路径。
- **FR-UC4-02（必须）** `POST /api/v1/schemes/{scheme_id}/activate` 必须原子地把目标方案置 `active=1`、其余置 0，且无需重启服务。
- **FR-UC4-03（必须）** 参数版本路径必须真实存在（如 `params/qinghe/calib-v1.yaml`）；不存在导致预报失败时必须在结果 `error` 与 `warnings` 中说明。
- **FR-UC4-04（应该）** 不显式传 `scheme_id` 时使用当前激活方案；显式指定不改变激活状态。

### 3.5 UC5 数据入库质控

- **FR-UC5-01（必须）** `POST /api/v1/ingest` 必须把原始报文原样写入 `raw_events`，记录 UTC+8 接收时间、来源、SHA256 与质检问题 JSON。
- **FR-UC5-02（必须）** 质控必须覆盖 6 类问题：`missing`（空值或 −999）、`negative`、`unordered`、`interval`（非 6 h）、`thiessen`（重算偏差 > 0.2 mm）、`duplicate`；严格模式下除插补成功外一律拒绝入库。
- **FR-UC5-03（必须）** 插补只允许连续不超过 2 个时段且两端有效；插补单元格 `quality_flag=1`，其余为 0。
- **FR-UC5-04（应该）** 摄取回执必须给出 `rows`、`quality_flag` 计数、`issues` 列表与 `raw_id`，以便定位原始 CSV 行。
- **FR-UC5-05（必须）** 严格模式为默认（请求体 `strict` 缺省为 `true`）；拒收时 HTTP 400，且原始报文仍必须先写入 `raw_events` 留档，错误信息包含 `raw_id` 便于追溯。
- **FR-UC5-06（必须）** 同一 `event_id` 重复摄取必须整体替换 `events` 中的派生行（保持 40 行），不得追加成 80 行；`raw_events` 保持 append-only，不因替换而删除。

## 4. 非功能性需求

| 类别 | 需求 | 验收口径 |
|---|---|---|
| 性能 | 单机单进程，40 步预报 < 2 s；无高并发目标（数据量仅 4 场 × 40 行）。 | `python -m pytest tests -q` 72 passed；单场 40 步实测 0.0036 s。 |
| 可用性 | `GET /health` 必须返回 `{status,version,db,ts}`，`db=ok` 表示 SQLite 可执行 `SELECT 1`。 | Compose 每 30 s 探活，5 s 超时，连续 5 次失败才 unhealthy。 |
| 安全权限 | 签发仅 validator/admin；其余角色 403。签名用 HMAC-SHA256，开发默认密钥仅本地使用，生产由 `QINGHE_SIGN_KEY` 覆盖。**角色由请求体自声明，系统本身不做身份认证**（教学简化，见 6.3）。 | 契约测试覆盖 403 路径；`signature.txt` 存在且一致。 |
| 审计留痕 | 原始报文与审计日志 append-only；快照含参数/配置指纹与 Python、依赖指纹。 | 触发器拒绝 UPDATE/DELETE；replay `identical=true`。 |
| 可维护性 | 配置全部外置（basin/mechanics/schemes/params），含换算系数 `u_conv` 与河道演算时段长 `dt_h`；核心为 4 个纯函数集合，参数只读、状态显式传入传出。 | 核心不 import I/O；新增流域不改核心代码；改 `dt_h` 后率定与预报同步生效（单测覆盖注入路径）。 |
| 可移植性 | Dockerfile + compose.yaml 可解析；UTF-8 无 BOM 文本；中文输出固定 `PYTHONUTF8=1`。 | `docker compose config` 通过；ruff/flake8 干净。 |

## 5. 外部接口（REST 契约）

以下为 24 个路径、27 个操作的完整清单；请求体、响应码与字段定义以 `docs/openapi.yaml`（OpenAPI 3.0.3）为唯一事实来源，本表只列方法、路径与用途。开发期 CORS 允许所有来源，生产部署前应收紧 `allow_origins`。

| 序号 | 方法 | 路径 | 用途 |
|---|---|---|---|
| 1 | GET | `/health` | 健康检查，验证 API 与 SQLite 可用性。 |
| 2 | POST | `/api/v1/ingest` | 摄取场次 CSV，执行六类质控并入库。 |
| 3 | POST | `/api/v1/forecasts` | 创建预报；sync 201 / async 202。 |
| 4 | GET | `/api/v1/forecasts/{forecast_id}` | 按编号读取完整预报，过程线从快照恢复。 |
| 5 | GET | `/api/v1/forecasts` | 分页查询预报，支持 event_id/status/limit/offset。 |
| 6 | GET | `/api/v1/forecasts/{forecast_id}/hydrograph.png` | 导出过程线 PNG，可叠加面雨量柱。 |
| 7 | GET | `/api/v1/forecasts/{forecast_id}/hydrograph.svg` | 导出过程线 SVG 矢量图。 |
| 8 | GET | `/api/v1/forecasts/{forecast_id}/result.json` | 读取快照中的完整 result.json。 |
| 9 | GET | `/api/v1/schemes` | 列出全部预报方案及激活状态。 |
| 10 | POST | `/api/v1/schemes` | 新增或更新方案，可选立即激活。 |
| 11 | POST | `/api/v1/schemes/{scheme_id}/activate` | 激活指定方案，无需重启。 |
| 12 | POST | `/api/v1/forecasts/{forecast_id}/issue` | 签发预报并生成快照签名；非 validator/admin 返回 403。 |
| 13 | POST | `/api/v1/forecasts/{forecast_id}/replay` | 重放并校验 `identical` 与 `max_abs_diff`。 |
| 14 | GET | `/api/v1/forecasts/{forecast_id}/audit` | 读取该预报的审计日志条目。 |
| 15 | POST | `/api/v1/corrections/run` | O1 实时滚动校正，返回开环/校正对比过程线与精度提升。 |
| 16 | GET | `/api/v1/alerts` | O2 查询超警记录及多通道推送回执。 |
| 17 | POST | `/api/v1/alerts/{forecast_id}/notify` | O2 手动补发或测试指定预报的预警 Webhook 推送。 |
| 18 | POST | `/api/v1/ensembles` | O3 并行演算 15 个降雨情景并生成置信区间与超警概率。 |
| 19 | GET | `/api/v1/ensembles` | O3 列出历史集合预报运行记录。 |
| 20 | GET | `/api/v1/ensembles/{ensemble_id}` | O3 按编号读取集合预报完整结果。 |
| 21 | GET | `/api/v1/ensembles/{ensemble_id}/fan.png` | O3 渲染 50%/90% 置信区间扇形图 PNG。 |
| 22 | GET | `/api/v1/forecasts/compare` | M3 跨方案对齐过程线与指标对比 JSON。 |
| 23 | GET | `/api/v1/forecasts/compare.png` | M3 跨方案过程线叠图 PNG。 |
| 24 | DELETE | `/api/v1/schemes/{scheme_id}` | M4 归档（逻辑删除）非激活方案，保留历史回放。 |
| 25 | POST | `/api/v1/qc/patrol` | UC5 触发自动数据质量巡检，隔离异常批次并 5 分钟内告警。 |
| 26 | GET | `/api/v1/qc/patrols` | UC5 查询历史自动质量巡检记录。 |
| 27 | POST | `/api/v1/scheduler/trigger` | M2 触发一次自主定时起报并记录审计。 |

此外，`GET /`（不含在 OpenAPI 业务契约内）托管 **O4 预报值班工作台**离线单页界面，通过上述 REST 接口串联 M1~M5 与 O1~O3 全流程。

错误语义：`ValueError → 400`、`PermissionError → 403`、`KeyError/FileNotFoundError → 404`、参数校验失败 `→ 422`、其他 `→ 500`。

## 6. 系统架构与技术选型权衡论证

### 6.1 分层与数据流

系统分为五层：数据接入/QC → 仓储/SQLite → 模型服务 → 应用层 → FastAPI 与导出。核心计算只依赖传入的参数与状态，所有 I/O 在仓储与服务层完成。

层间唯一的数据入口是 `src/service/pipeline.py:load_event_frame()`：预报取输入时优先读 `events` 表（已过六类质控），表内无该场次才回退原始 CSV 并当场严格质控，两条路径都会校验时间轴严格 6 h 且无空值，来源写入快照 `manifest.json` 的 `input_source`。因此质控不是旁挂流程，而是预报的必经前置。

### 6.2 选型理由（务实口径）

- **SQLite 而非 PostgreSQL**：真实数据量是 4 场 × 40 行、6 个站点、单文件库，且部署目标是单机值班环境。SQLite 零运维、单文件备份、事务足够；仓储层接口抽象（`ForecastRepository`）是为了隔离 SQL、便于单测与未来替换存储，而不是为高并发横向扩展。
- **FastAPI**：Pydantic 直接校验请求与响应，便于把 `docs/openapi.yaml` 作为冻结契约并与生成 schema 对齐；单进程 `uvicorn` 足够，APScheduler 以后台线程执行 300 s 巡检，异步模式用 `BackgroundTasks` 排队。没有消息队列、没有副本、没有自动故障转移。
- **纯函数核心**：`src/core` 中 9 个模块把 16 个参数只读传入、7 个状态显式返回，逐时段水量平衡断言可在单测中直接验证；截断告警单独记账。这样 bit-exact 重构可用黄金回归校验（DC 偏差 0.000000）。
- **不采用微服务**：团队规模与数据量不支持分布式复杂度；模块化通过分层与接口实现，部署是一个容器进程。Docker 镜像只封装 FastAPI 进程与只读数据源，不内置中文字体。

### 6.3 边界与已知限制

容器崩溃期间不提供服务，恢复依赖 `restart: unless-stopped` 与人工巡检；容器以非 root（uid 10001）运行，沿用旧版本创建的命名卷需先修正属主（见运维手册 1.5）；**系统无身份认证**：`role` 由请求体自声明，任何人都能填 `validator` 完成签发，因此只能用于教学演示，生产部署必须在网关层完成认证与授权；slim 镜像缺中文字体会回退 DejaVu Sans，PNG/SVG 仍可生成但中文标题可能显示方框；宿主数据库的快照路径为 Windows 绝对路径，不应直接拷入容器长期使用。

## 7. 用例图

Mermaid 没有独立的 UML 用例图类型，此处用 `flowchart` 表达同一套语义：圆角节点为用例，矩形为参与者，实线为关联，虚线箭头标注 `<<include>>` / `<<extend>>`。

```mermaid
flowchart LR
    A1[值班预报员]
    A2[值班长]
    A3[系统管理员]
    A4[定时任务]
    UC1([UC1 一键与定时预报])
    UC2([UC2 签发预报])
    UC3([UC3 留痕与重放])
    UC4([UC4 方案管理])
    UC5([UC5 数据入库质控])
    A1 --- UC1
    A1 --- UC5
    A2 --- UC2
    A2 --- UC3
    A3 --- UC4
    A4 --- UC1
    UC1 -.->|<<include>>| UC5
    UC2 -.->|<<include>>| UC1
    UC2 -.->|<<include>>| UC3
    UC4 -.->|<<extend>>| UC3
    UC3 -.->|<<extend>>| UC4
```

关系说明：预报必须以“数据已入库且通过质控”为前提，故 UC1 `<<include>>` UC5；签发必须先有可签发的预报结果、且必须留痕，故 UC2 `<<include>>` UC1 与 UC3。方案管理在留痕之外可选地记录方案变更，重放在留痕之外可选地校验方案切换后的可复现性，两向均为 `<<extend>>`（可选扩展，不是必经路径）。

## 8. 数据流图

### 8.1 DFD 0 层

```mermaid
flowchart LR
    E1[外部: 6 雨量站原始 CSV]
    E2[外部: 值班预报员]
    E3[外部: 值班长]
    E4[外部: 定时任务]
    P0[过程 P0: 青河洪水预报系统]
    D1[(数据存储: SQLite 与快照)]
    E1 -->|F1 原始场次 CSV| P0
    E2 -->|F2 预报与签发指令| P0
    E3 -->|F3 签发与重放请求| P0
    E4 -->|F4 300 秒巡检触发| P0
    P0 -->|F5 过程线 PNG SVG JSON| E2
    P0 -->|F6 审计与签发回执| E3
    P0 -->|F7 事件 方案 预报 快照 审计| D1
    D1 -->|F8 场次与参数读取| P0
```

### 8.2 DFD 1 层

```mermaid
flowchart LR
    E1[外部: 原始 CSV]
    E2[外部: 值班预报员]
    E3[外部: 值班长]
    E4[外部: 定时任务]
    P1[P1 接入与质控]
    P2[P2 预报计算]
    P3[P3 签发与审计]
    P4[P4 方案管理]
    D1[(D1 raw_events)]
    D2[(D2 events)]
    D3[(D3 schemes)]
    D4[(D4 forecasts)]
    D5[(D5 snapshots)]
    D6[(D6 audit_log)]
    D7[(D7 alerts)]
    E1 -->|F1 原始报文| P1
    P1 -->|F2 六类质检结果| D1
    P1 -->|F3 合格场次与质量标记| D2
    E2 -->|F4 创建预报请求| P2
    E4 -->|F5 queued 巡检| P2
    D2 -->|F6 面雨量与初始状态| P2
    D3 -->|F7 激活参数方案| P2
    P2 -->|F8 过程线与指标| D4
    P2 -->|F9 五件套快照| D5
    P2 -->|F10 越限告警| D7
    E3 -->|F11 签发请求| P3
    D4 -->|F12 预报结果| P3
    D5 -->|F13 参数指纹与签名| P3
    P3 -->|F14 审计记录| D6
    P3 -->|F15 签发回执| E3
    E2 -->|F16 方案增删改与激活| P4
    P4 -->|F17 方案登记| D3
```

## 9. 完整数据字典

### 9.1 数据流

| 编号 | 名称 | 起点 → 终点 | 主要字段 | 类型/单位 | 来源 |
|---|---|---|---|---|---|
| F1 | 原始报文 | E1 → P1 / P1 → D1 | `event_id`、`received_at`、`source_uri`、`sha256`、`payload_text`、`issues_json` | TEXT/TEXT/TEXT/TEXT/TEXT/TEXT | `POST /api/v1/ingest` 提交 CSV |
| F2 | 六类质检结果 | P1 → D1 | `missing`、`negative`、`unordered`、`interval`、`thiessen`、`duplicate` | 枚举字符串 + 行号 | `src/ingestion/qc.py` |
| F3 | 合格场次 | P1 → D2 | `timestamp`、`station_rain_json`、`areal_p`、`em`、`q_obs`、`thiessen_recalc`、`quality_flag` | TEXT/JSON/REAL/REAL/REAL/REAL/INT；mm、m³/s | 原始 CSV 经泰森加权 |
| F4 | 创建预报请求 | E2 → P2 | `event_id`、`scheme_id`、`mode`、`operator` | STRING/STRING/枚举 sync or async/STRING | `POST /api/v1/forecasts` |
| F5 | queued 巡检 | E4 → P2 | `status=queued`、`created_at` | STRING/DATE-TIME | APScheduler 300 s |
| F6 | 面雨量与初始状态 | D2 → P2 | `面雨量P(mm)`、`蒸发皿EM(mm)`、`WU/WL/WD/S/QS/QI/QG` | REAL × 9；mm、m³/s | `events` 表 / `events_index.csv` |
| F7 | 激活参数方案 | D3 → P2 | `scheme_id`、`param_version`、`basin_config`、`active=1` | STRING × 3/INT | `schemes` 表 |
| F8 | 过程线与指标 | P2 → D4 | `dc`、`rmse`、`peak_error`、`time_error`、`hydrograph`、`warnings` | REAL × 4/JSON/JSON | `src/core/simulate.py` + `metrics.py` |
| F9 | 五件套快照 | P2 → D5 | `input.csv`、`initial_state.json`、`manifest.json`、`result.json`、`signature.txt` | 文件；UTF-8 | `src/service/snapshot.py` |
| F10 | 越限告警 | P2 → D7 | `forecast_id`、`level`、`threshold`、`value`、`ts` | STRING/STRING/REAL/REAL/TEXT；m³/s | 500/900 m³/s 阈值 |
| F11 | 签发请求 | E3 → P3 | `role`、`operator`、`note` | STRING × 3 | `POST /issue` |
| F12 | 预报结果 | D4 → P3 | `status`、`dc`、`rmse`、`snapshot_id` | STRING/REAL/REAL/STRING | `forecasts` 表 |
| F13 | 参数指纹与签名 | D5 → P3 | `input_sha256`、`param_sha256`、`signature` | TEXT × 3；HMAC-SHA256 | `snapshots` 表 / `manifest.json` |
| F14 | 审计记录 | P3 → D6 | `ts`、`actor_role`、`operator`、`action`、`target_id`、`signature` | TEXT × 6 | `src/service/issuer.py` |
| F15 | 签发回执 | P3 → E3 | `issue_id`、`published`、`snapshot_id`、`signature` | INT/BOOL/STRING/STRING | `POST /issue` 响应 |
| F16 | 方案变更请求 | E2 → P4 | `scheme_id`、`model_version`、`param_version`、`basin_config`、`activate` | STRING × 4/BOOL | `POST /schemes`、`/activate` |
| F17 | 方案登记 | P4 → D3 | `scheme_id`、`model_version`、`param_version`、`basin_config`、`active` | STRING × 4/INT | `src/service/scheme.py` |
| F0-5 | 过程线导出 | P0 → E2 | PNG/SVG 二进制与 JSON 结果 | image/png、image/svg+xml、application/json | `/hydrograph.png`、`/hydrograph.svg`、`/result.json` |
| F0-6 | 审计与签发回执 | P0 → E3 | `AuditItem` 列表与 `IssueResult` | JSON | `/audit`、`/issue` |
| F0-7 | 登记写入 | P0 → D1 | events/schemes/forecasts/snapshots/audit_log/alerts 全字段 | 见 9.2 | 仓储层 |
| F0-8 | 场次与参数读取 | D1 → P0 | 场次 CSV、参数 YAML、配置 YAML | 文件/TEXT | `configs/`、`params/` |

### 9.2 数据存储

| 存储 | 内容 | 关键字段 | 约束 |
|---|---|---|---|
| D1 `raw_events` | 原始报文 | `id`、`event_id`、`received_at`、`source_uri`、`sha256`、`payload_text`、`quality_flag`、`issues_json` | append-only，触发器禁止 UPDATE/DELETE |
| D2 `events` | 质控后逐时段数据 | `timestamp`、`station_rain_json`、`areal_p`、`em`、`q_obs`、`thiessen_recalc`、`quality_flag`、`raw_id` | 6 h 间隔，`quality_flag` 0/1；同一 `event_id` 重复摄取整体替换 |
| D3 `schemes` | 预报方案 | `scheme_id` 主键、`model_version`、`param_version`、`basin_config`、`active` | 同时最多一个 `active=1` |
| D4 `forecasts` | 预报登记 | `forecast_id` 主键、`event_id`、`scheme_id`、`status`、`dc`、`rmse`、`peak_error`、`time_error`、`warnings_json`、`snapshot_id` | status 为 success/failed/queued |
| D5 `snapshots` | 快照登记 | `snapshot_id` 主键、`forecast_id`、`dir_path`、`input_sha256`、`param_sha256`、`signature`、`replay_ok` | 与五件套一一对应 |
| D6 `audit_log` | 审计日志 | `ts`、`actor_role`、`operator`、`action`、`target_id`、`snapshot_id`、`signature`、`detail_json` | append-only，触发器禁止 UPDATE/DELETE |
| D7 `alerts` | 越限告警 | `forecast_id`、`level`、`threshold`、`value`、`ts` | 阈值 500/900 m³/s 来自 `configs/basin.yaml` |

### 9.3 场次 CSV 列（events/event1.csv ～ event4.csv，每场 40 行）

| 列名 | 类型 | 单位 | 说明 |
|---|---|---|---|
| `时间` | DATETIME | UTC+8 | 严格递增且相邻间隔 6 h |
| `P_青岭(mm)` … `P_梅溪(mm)` | REAL × 6 | mm/6h | 6 站时段雨量 |
| `面雨量P(mm)` | REAL | mm/6h | 泰森加权面雨量，重算 atol=0.2 mm |
| `蒸发皿EM(mm)` | REAL | mm/6h | 蒸发皿观测，EP = K·EM |
| `实测流量Q(m3/s)` | REAL | m³/s | 青河水文站出口流量 |

### 9.4 快照五件套

| 文件 | 格式 | 内容 |
|---|---|---|
| `input.csv` | UTF-8 BOM CSV | 该场预报输入（面雨量、蒸发、初始状态所需列） |
| `initial_state.json` | JSON | 7 状态初值 `WU/WL/WD/S/QS/QI/QG` |
| `manifest.json` | JSON | 方案、参数与配置 SHA256、输入来源 `input_source`（events 表 / 原始 CSV 经质控）、操作人、UTC+8 时间、Python 版本、requirements 指纹 |
| `result.json` | JSON | 过程线、DC/RMSE/峰值误差、告警列表 |
| `signature.txt` | TEXT | HMAC-SHA256 签名，用于 replay 一致性校验 |

## 10. 核心业务顺序图

```mermaid
sequenceDiagram
    participant FE as 前端界面 <<Boundary>>
    participant API as API 网关 <<Boundary>>
    participant FC as 预报控制器 <<Control>>
    participant FS as 预报服务 <<Control>>
    participant IS as 签发服务 <<Control>>
    participant RP as 仓储 SQLite <<Entity>>
    participant SN as 快照目录 <<Entity>>
    FE ->> API: POST /api/v1/forecasts
    activate API
    API ->> FC: create_forecast
    activate FC
    FC ->> FS: 调用纯函数 simulate
    activate FS
    FS ->> RP: 读取场次与激活方案
    activate RP
    RP -->> FS: 面雨量 初始状态 参数
    deactivate RP
    FS -->> FC: 过程线 DC RMSE 告警
    deactivate FS
    FC ->> RP: 写入 forecasts
    FC ->> SN: 写入五件套快照
    deactivate FC
    API -->> FE: 201 与 forecast_id
    deactivate API
    FE ->> API: POST /issue role=validator
    activate API
    API ->> IS: issue_forecast
    activate IS
    IS ->> RP: 读取预报状态
    alt 角色为 validator 或 admin 且状态 success
        IS ->> RP: 追加 audit_log
        IS ->> SN: 写入 signature.txt
        IS -->> API: published true 与签名
    else 角色无权限或状态非 success
        IS -->> API: 403 或 400
    end
    deactivate IS
    API -->> FE: 签发回执或错误
    deactivate API
```

## 11. 领域与设计类图

```mermaid
classDiagram
    class SimulationResult {
        +ndarray Q
        +ndarray Q_in
        +dict~str,float~ state_end
        +list~WaterBalanceWarning~ warnings
        +as_dict() dict
    }
    class Forecast {
        +str forecast_id
        +str event_id
        +str status
        +float dc = None
        +float rmse = None
        +create(event_id: str, scheme_id: str = None) dict
    }
    class ForecastService {
        -ForecastRepository repo
        -SnapshotStore snapshots
        +create_forecast(event_id: str, scheme_id: str = None) dict
        +get_forecast(forecast_id: str) dict
    }
    class Issuer {
        +set~str~ ALLOWED_ISSUE_ROLES
        +issue_forecast(forecast_id: str, role: str, operator: str) dict
        +replay_forecast(forecast_id: str) dict
    }
    class ForecastRepository {
        <<Interface>>
        +save(forecast: dict) str
        +find(forecast_id: str) dict
    }
    class SqliteForecastRepo {
        -str db_path
        +save(forecast: dict) str
        +find(forecast_id: str) dict
    }
    class SnapshotStore {
        -Path root
        +write(forecast_id: str, files: list~str~) str
        +verify(snapshot_id: str) bool
    }
    class XajEngine {
        <<PureFunctions>>
        +simulate(P: Sequence, EM: Sequence, prm: Mapping, state0: Mapping) SimulationResult
        +evapotranspire(P: float, EP: float, WU: float, WL: float, WD: float) tuple
    }
    ForecastRepository <|-- SqliteForecastRepo
    ForecastService o-- ForecastRepository
    ForecastService *-- SnapshotStore
    ForecastService ..> XajEngine
    Issuer ..> ForecastRepository
    ForecastService -- Forecast
```

类图说明：`ForecastRepository <|-- SqliteForecastRepo` 为泛化；`ForecastService o-- ForecastRepository` 为聚合（仓储可替换）；`ForecastService *-- SnapshotStore` 为组合（快照目录随服务生命周期）；`ForecastService ..> XajEngine` 与 `Issuer ..> ForecastRepository` 为依赖；`ForecastService -- Forecast` 为关联。

## 12. 四个核心方法流程图

### 12.1 三层蒸散发

```mermaid
flowchart TD
    S0([开始: 时段 t]) --> A[读取 P EP WU WL WD]
    A --> Q1{WU + P >= EP ?}
    Q1 -->|是| B[EU = EP EL = 0 ED = 0]
    Q1 -->|否| C[EU = WU + P]
    C --> Q2{WL >= C × WLM ?}
    Q2 -->|是| D[EL = min 剩余蒸散 × WL / WLM]
    Q2 -->|否| Q3{WL >= C × 剩余蒸散 ?}
    Q3 -->|是| E[EL = C × 剩余蒸散 ED = 0]
    Q3 -->|否| F[EL = WL ED = min 深层需求 WD]
    B --> G[E = EU + EL + ED]
    D --> G
    E --> G
    F --> G
    G --> Z([返回 E EU EL ED])
```

### 12.2 蓄满产流

```mermaid
flowchart TD
    S0([开始: PE W0]) --> A[WM = WUM + WLM + WDM]
    A --> B[W_over = max W0 - WM 0]
    B --> Q1{PE <= 0 ?}
    Q1 -->|是| C[R = W_over R_perm = 0 RIM = 0 FR = 0]
    Q1 -->|否| D[W = min W0 WM 计算 WMM 与 A0]
    D --> Q2{PE + A0 < WMM ?}
    Q2 -->|是| E[R = PE - WM + W + 容量曲线项]
    Q2 -->|否| F[R = PE - WM + W]
    E --> G[R = max R 0 + W_over]
    F --> G
    G --> H[RIM = PE × IM R_perm = R - W_over FR = R_perm / PE]
    H --> Z([返回 R R_perm RIM FR W_over])
```

### 12.3 三水源划分

```mermaid
flowchart TD
    S0([开始: R_perm FR S0]) --> A[S = 截断 S0 至 0 与 SM]
    A --> Q1{R_perm <= 0 或 FR <= 0 ?}
    Q1 -->|是| B[三水源置 0 S1 = S 并校验自由水平衡]
    Q1 -->|否| C[计算 SMM 与 AU 得 RB]
    C --> D[RI = KI × S × FR RG = KG × S × FR]
    D --> Q2{RI + RG > RB ?}
    Q2 -->|是| E[等比缩减 RI 与 RG 保证守恒]
    Q2 -->|否| F[RS = RB - RI - RG]
    E --> F
    F --> G[S_raw = S + R_perm - 三水源出流]
    G --> H[S1 = 截断 S_raw 至 0 与 SM]
    H --> I[上界溢出补回 RS 下界截断单独告警]
    I --> Z([返回 RS RI RG S1])
```

### 12.4 汇流主循环

```mermaid
flowchart TD
    S0([开始: RS RI RG 序列]) --> A[U_CONV = F / 3.6dt = 92.592592]
    A --> B[逐时段 QS = CS × QS + 换算项]
    B --> C[逐时段 QI = CI × QI + 换算项]
    C --> D[逐时段 QG = CG × QG + 换算项]
    D --> E[Q_in = QS + QI + QG]
    E --> Q1{C0 + C1 + C2 == 1 ?}
    Q1 -->|否| X[抛出 ValueError 终止]
    Q1 -->|是| F[马斯京根逐时段演算]
    F --> Q2{当前时段 t < n ?}
    Q2 -->|是| B
    Q2 -->|否| Z([返回 Q Q_in QS QI QG])
```

## 13. 验收映射

| 用例 | 对应需求 | 验收证据 |
|---|---|---|
| UC1 | FR-UC1-01 ～ 07 | 单测与 e2e；event4 DC = 0.999053 ≥ 0.85；单场 < 2 s；整场闭合残差 1e-13 量级且两类注入缺陷均可触发 |
| UC2 | FR-UC2-01 ～ 04 | 契约测试 403 路径；签发回执与 `signature.txt` |
| UC3 | FR-UC3-01 ～ 04 | replay `identical=true`、`max_abs_diff=0.0`；触发器与审计查询 |
| UC4 | FR-UC4-01 ～ 04 | 方案接口契约测试；切换无需重启 |
| UC5 | FR-UC5-01 ～ 06 | 六类质控单测；泰森 atol = 0.2 mm；严格模式 400 且 events 表零写入；重复摄取后仍 40 行；quality_flag 标记 |
