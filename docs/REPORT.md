# 青河流域洪水预报系统 实践总结报告

> **模板说明**：个人分工与工程复盘为按 3~4 人角色代拟的示例内容（不写真名），提交前请替换为真实小组成员与分工。

## 1. 一期模型原理

一期交付的是新安江模型正向引擎，位于 `src/core/`：`evapotranspire.py`、`runoff.py`、`split_sources.py`、`route.py`、`simulate.py`、`water_balance.py`、`metrics.py`、`types.py`、`config.py`。其中蒸散发、蓄满产流、三水源划分、汇流四个计算环节保持纯函数：16 个参数（K、WUM、WLM、WDM、C、B、IM、SM、EX、KI、KG、CS、CI、CG、KE、X）只读传入，7 个状态（WU、WL、WD、S、QS、QI、QG）显式返回，不做任何文件 I/O。

**三层蒸散发**：蒸散发能力 EP = K·EM。若 WU + P ≥ EP，则全部由上层供给；否则先用尽上层，再按 WL 与 C·WLM 的关系决定中层供给量，不足时由深层补充且不超过 WD。函数返回 (E, EU, EL, ED)，上层按土壤水量平衡重新分配三层蓄水，不回写传入状态。

**蓄满产流**：容量 WM = WUM + WLM + WDM；串层溢出 `W_over = max(W0 − WM, 0)` 直接产流、绕过土壤库；由蓄水容量曲线指数 B 求产流 R，透水面积产流 `R_perm = R − W_over`，不透水产流 `RIM = PE·IM` 直接进入地表径流，产流面积比 `FR = R_perm / PE` 供水源划分使用。

**三水源划分**：自由水蓄水库容量 SM，指数 EX；`RB` 为总出流，`RI = KI·S·FR`、`RG = KG·S·FR`，`RS = RB − RI − RG`；若 RI + RG 超过 RB 则等比缩减。自由水更新采用守恒形式 `S_raw = S + R_perm − (RS + RI + RG)`，超过 SM 的溢出补回 RS，低于 0 的下界截断单独告警。

**线性水库 + 马斯京根**：地表、壤中、地下分别用消退系数 CS、CI、CG 的线性水库汇流（v2 地表由单位线改为线性水库），换算系数 `U_CONV = F/(3.6·Δt) = 92.592592`（数据包中的 92.6 是显示取整，不可用于计算）。三水源出流相加得 Q_in，再经马斯京根 (KE, X) 演算至青河水文站；系数满足 `C0 + C1 + C2 = 1`，否则抛 ValueError。

**整场闭合校验**：逐时段式与状态更新式同源（残差恒为 0，实测四场共 160 个时段最大 1.4e-14，全是浮点舍入），只能发现算式漂移。因此在 `simulate()` 收尾处再汇总一次整场账目：`Σ(P−E) − Σ(RS+RI+RG) − ΔW − ΔS + IM·ΣPE⁺ − Σ截断 = 0`，用三水源实际出流对账，把"土壤库 → 自由水库 → 三水源"整条链串起来。四场实测残差为 1e-13 量级；单测对"三水源出流整体乘 0.99"和"自由水蓄量不跨时段更新"两种注入缺陷都能触发断言（后者必须用 ΔS≠0 的初始参数集才可见——率定参数下 S 首末都等于 SM，ΔS=0 会让这类错误隐形）。

**水量平衡断言设计**：逐时段检查两条恒等式——土壤库 `|(P−E−R_perm−W_over) − (W1−W0) − trunc_W| < 1e-6·max(P, 1.0)`，自由水 `|R_perm − (RS+RI+RG) − (S1−S0) − trunc_S| < 1e-6·max(R_perm, 1.0)`。截断是合法行为，必须先从残差扣除再按相对容差判定，并用 `WaterBalanceWarning` 单独记账；这样既能抓住真实的质量守恒错误，又不会把正常截断误报为失败。

## 2. 率定与检验结果

率定用 `scripts/calibrate.py`：scipy `differential_evolution`（strategy=best1bin、popsize=15、maxiter=80、seed=42 与 2024）+ 局部精化（L-BFGS-B / Nelder-Mead），目标函数 `1 − mean(DC1..3) + 0.01·max(0, −min(DC))`，边界取 `params/qinghe/initial.yaml` 的参考范围。只用 event1～3 入目标函数；event4 由 `python -m src.cli.evaluate --event event4` 一次性盲评，不回调参数。最终参数写入 `params/qinghe/calib-v1.yaml`，sha256 `23a2b1741985e0d6c8626b80ec839b2add0594eb31ea723c8d43797d23d97249`。

| 场次 | 用途 | 基线 DC | 率定后 DC | 率定后 RMSE (m³/s) | 峰值误差 | 峰现时差 |
|---|---|---|---|---|---|---|
| event1 | 率定 | 0.818689 | **0.999738** | 1.215545 | −1.402251% | 0 |
| event2 | 率定 | 0.749507 | **0.998388** | 9.158683 | +1.912929% | 0 |
| event3 | 率定 | 0.736270 | **0.999730** | 3.012485 | +0.543354% | 0 |
| event4 | 检验（盲评一次） | 0.809770 | **0.999053** | 3.502482 | +1.640094% | +1 |

注：基线一栏只保留了四项 DC（来自初始参数实验输出）；对应场次的基线 RMSE 与峰值误差未随实验留存，表中不虚构数值。率定后逐场指标见 `figures/metrics_table.csv` 与 `figures/metrics.json`；过程线见 `figures/hydrographs.png` 和 `figures/hydrographs.svg`。

**event4 误差分析**：event4 是完全未参与率定的检验场次，DC = 0.999053，RMSE = 3.502482 m³/s，峰值偏高 1.640094%，峰现时间晚 1 个时段（6 h）。峰值偏差在可接受范围内，RMSE 相对洪峰值量级较小；峰现时差 +1 说明马斯京根演算在洪峰附近略有滞后，但没有改变过程线整体形态。按课程判据 **DC ≥ 0.85 硬门禁 PASS**，同时满足数据包中甲级 DC ≥ 0.90 的参考等级。检验脚本 `src/cli/evaluate.py` 对 `data_source.validation` 中的场次直接判定，低于 0.85 以退出码 1 结束。

## 3. 参数敏感性图表分析

敏感性实验以率定后的主参数集为基点，对 event1～3 的每个参数施加 ±10% 扰动，统计 DC 与洪峰均值变化，产物为 `figures/sensitivity.csv` 和 `figures/sensitivity.png`。

- **DC 最敏感**：CG（+10% → −0.002256）、WUM（−10% → −0.002128）、K（+10% → −0.000962）。三者都是控制水量消退与土壤蓄水容量的核心参数。
- **洪峰最敏感**：WUM（−10% → 洪峰 +23.26 m³/s）；CG 上下扰动约 ±16 m³/s；K 约 +11.10 / −15.28 m³/s。
- **影响较小**：KI、SM 引起的洪峰变化均小于 6 m³/s，CI、KG 居中。

关键观察：所有 DC 变化量都小于 0.003，即使洪峰变化可达二十余 m³/s，DC 仍几乎不变。这说明目标函数在率定解附近是**平坦最优**——DC 对参数不敏感，靠单一 DC 指标无法唯一确定参数，也为下一节的异参同效提供了直接证据。因此率定结论应表述为“达到精度要求的等价参数组”，而不是“恢复了真值”。

## 4. 异参同效讨论

两次不同种子的差分进化各得到一组参数，样本内 DC 相差仅 0.000009，但物理含义明显不同（`figures/equifinality.csv`、`figures/equifinality.png`）：

| 参数 | 主参数集 calib-v1 | 备选集 calib-v1-alt |
|---|---|---|
| K | 0.755035 | 0.922（seed 2024 结果，见说明） |
| WUM | 24.56117 | 12.93 |
| IM | 0.001122 | 0.0216 |
| EX | 1.915296 | 0.517 |
| KI / KG | 0.172276 / 0.162773 | 0.162112 / 0.182032 |
| CS / CI / CG | 0.624642 / 0.554818 / 0.951989 | 0.627841 / 0.529250 / 0.956473 |
| 样本内 DC 均值 | 0.999285 | 0.999276 |

> 说明：K、WUM、IM、EX 的差异按率定实验两组解的对照值四舍五入列示；KI/KG/CS/CI/CG 六位小数取自 `figures/equifinality.csv`，与参数文件一致。

盲评 event4 的对比：

| 参数集 | 盲评 DC | RMSE (m³/s) | 峰值误差 | 峰现时差 |
|---|---|---|---|---|
| calib-v1 | 0.999053 | 3.502482 | +1.640094% | +1 |
| calib-v1-alt | 0.998770 | 3.992195 | +2.891266% | +1 |

两组参数在完全未参与率定的场次上都远高于 0.85 门槛，主参数集略优但差距很小。结论：在平坦最优区域，多组物理上不同的参数可以产生几乎相同的水文响应；率定结果只保证预报精度，不保证参数可识别性。因此系统把参数版本、配置 SHA256 与快照签名一起固化，方案切换后仍按快照登记重放，避免“看似等价、实际不可复现”的风险。

## 5. 二期系统架构设计

二期在一期纯函数引擎之上补齐服务化闭环，五层结构如下。

```mermaid
flowchart LR
    L1[L1 接入与质控] --> L2[L2 仓储 SQLite]
    L2 --> L3[L3 模型服务与快照]
    L3 --> L4[L4 应用编排]
    L4 --> L5[L5 FastAPI 与导出]
    L5 -->|签发 重放 审计| L4
```

**模块实现小结（M1～M5）**：

- **M1 数据接入与仓储**：`src/ingestion/{reader,qc,thiessen}.py` 解析 `utf-8-sig` CSV、执行六类质控；`src/repository/{db,repo,schema.sql}` 建 7 张表（raw_events、events、schemes、forecasts、snapshots、audit_log、alerts），raw_events 与 audit_log 有 append-only 触发器。严格模式默认开启：除短时缺测插补外任何问题都拒绝入表（HTTP 400，原始报文仍先留档并回传 `raw_id`）；同一场次重复摄取整体替换 `events` 行，不会把 40 行写成 80 行。
- **M1→M2 输入装配**：`src/service/pipeline.py:load_event_frame()` 是质控与预报之间唯一入口——优先消费 `events` 表，库中无该场次才回退原始 CSV 并当场严格质控，两条路径都复核 6 h 等间隔与非空值；来源写进快照 `manifest.json` 的 `input_source`，签发时能看出这次预报用的是哪一份数据。
- **M2 模型服务与快照**：`src/service/{forecast,snapshot,replay_core}.py` 调用核心 simulate，落盘五件套 `input.csv`、`initial_state.json`、`manifest.json`、`result.json`、`signature.txt`，并用 HMAC-SHA256 签名。
- **M3 API 与导出**：`src/api/{app,deps,schemas}.py` 暴露 14 个操作，`GET /health`、`POST /api/v1/ingest`、`POST /api/v1/forecasts`、`GET /api/v1/forecasts/{forecast_id}`、`GET /api/v1/forecasts`、`GET /api/v1/forecasts/{forecast_id}/hydrograph.png`、`GET /api/v1/forecasts/{forecast_id}/hydrograph.svg`、`GET /api/v1/forecasts/{forecast_id}/result.json`，契约冻结在 `docs/openapi.yaml`。
- **M4 签发、重放与审计**：`src/service/issuer.py` 实施 validator/admin 角色校验（否则 403）、签发与重放；实测 replay `identical=True`、`max_abs_diff=0.0`；审计条目通过 `GET /api/v1/forecasts/{forecast_id}/audit` 读取。越限判定由 `src/service/alerts.py` 按 `configs/basin.yaml` 的 500/900 m³/s 阈值给出 P1/P0 级别，写 `alerts` 表并并入 `warnings`。
- **M5 方案管理与运行支撑**：`src/service/{scheme,scheduler}.py` 支持方案热切换（无需重启）与 APScheduler 每 300 秒巡检 queued 预报；`configs/`、`params/` 外置全部阈值与参数；Dockerfile、compose.yaml、CI 工作流完成交付。

**快照/重放/审计机制**：快照的 manifest 记录参数与配置 SHA256、操作人、UTC+8 时间、Python 版本与依赖指纹；signature.txt 保存 HMAC-SHA256 签名。重放按快照登记重新读取输入与参数，要求结果与 `result.json` 逐值一致（实测最大绝对差 0.0）。签发与重放都向 append-only 的 audit_log 追加记录，形成“谁在何时用什么参数发布了什么结果”的可追溯链。

## 6. 测试覆盖率与 CI 门禁

`python -m pytest tests -q` 实测 **72 passed**。构成：49 个单元测试（纯函数、逐时段与整场水量平衡、指标、配置、质控、汇流守恒、输入装配、调度巡检复用编号、越限分级、`dt_h` 注入）、11 个契约/端到端测试，其余 12 项为黄金回归与检验场次隔离守卫相关测试。黄金回归 `python tests/regression.py` 对四场洪水重考，DC 相对黄金基线偏差均为 **0.000000**，参数指纹一致。隔离守卫 `python scripts/check_event4_isolation.py` 检查率定白名单仅 event1～3，且率定/核心/服务源码未出现检验场次字面量。

静态检查：`python -m ruff check .` → All checks passed；`python -m flake8 src tests --max-line-length=100` → clean。契约对齐：`python scripts/check_openapi.py` 通过（12 paths / 14 operations）。新增文档守门：`scripts/check_mermaid.py` 与 `scripts/check_docs.py` 均以退出码 0 通过。

CI 位于 `.github/workflows/ci.yml`，在 push 与 pull_request 上触发，顺序执行：安装依赖 → ruff → 单元测试 → 黄金回归 → 契约与 e2e → event4 隔离守卫 → harness 工作台守门；环境固定 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`，Python 3.12。

证据占位（提交前替换为真实截图）：

- `[此处粘贴 CI Actions 通过截图]`
- `[此处粘贴 ruff 与 pytest 72 passed 截图]`
- `[此处粘贴黄金回归与隔离守卫通过截图]`

## 7. Docker 验证状态

**已验证**：`docker compose config` 解析通过，compose.yaml 中服务、端口、命名卷与 healthcheck 配置合法。

**未执行**：当前开发环境 Docker daemon 不可用，因此 `docker compose up -d --build` 的实际镜像构建与容器健康检查**没有运行**，不宣称镜像已通过运行时验证。复核者可在 daemon 可用时执行：

```bash
docker compose up -d --build
docker compose ps
docker compose exec api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=3).read().decode())"
```

期望 `/health` 返回 `status=ok`、`db=ok`。已知限制：slim 镜像未安装中文字体，matplotlib 回退 DejaVu Sans，PNG/SVG 可生成但中文标注可能显示方框；镜像内不烘入宿主数据库与快照，首次启动由 `open_repository()` 自动建库。容器以非 root（uid 10001）运行，若沿用旧版本 root 创建的命名卷需先修正属主，否则 `/health` 会报 `db=error`（步骤见运维手册 1.5）。

## 8. 个人分工（示例角色，提交前替换）

- **模型与算法**：实现 `src/core/{evapotranspire,runoff,split_sources,route,simulate,water_balance,metrics,types,config}.py`；完成 `scripts/{calibrate,baseline,experiments}.py` 与 `src/cli/evaluate.py`；产出 `figures/` 全部图表与 `params/qinghe/calib-v1.yaml`。
- **数据与后端**：实现 `src/ingestion/*`、`src/repository/{db,repo,schema.sql}`、`src/service/{forecast,scheme,ingest_service,snapshot,replay_core,issuer,scheduler}.py`、`src/api/*`；维护 `configs/*` 与 `docs/openapi.yaml` 对齐。
- **测试与质量**：编写 `tests/unit/*`、`tests/contract/*`、`tests/e2e/*`、`tests/regression/*`、`tests/test_event4_isolation.py`；维护 `.github/workflows/ci.yml` 与 `scripts/check_event4_isolation.py`，执行 72 项测试与静态检查。
- **文档与部署**：编写 `README.md`、`docs/SRS.md`、`docs/REPORT.md`、`docs/OPS_MANUAL.md`；维护 `scripts/{check_openapi,check_mermaid,check_docs}.py`、`Dockerfile`、`compose.yaml` 与截图证据。

## 9. 工程复盘

**做得好的地方**

- 纯函数核心 + 显式状态使重构可做到 bit-exact：黄金回归四场 DC 偏差均为 0.000000，证明改写没有改变数值语义。
- 把 event4 的隔离做成机制而非约定：`configs/basin.yaml` 白名单 + `check_event4_isolation.py` 守门，盲评只运行一次且硬门禁 DC ≥ 0.85 实测通过。
- 水量平衡断言把“截断”与“守恒破坏”分开记账，单测能直接定位到具体时段与变量，调试成本显著下降。

**困难与处置**

- 16 维率定：差分进化配合局部精化、两组种子对照、样本内 DC 差 0.000009 的异参同效现象，提醒我们不能把参数当真值；最终用快照固化参数指纹来消解复现风险。
- 异步模式的线程安全：后台任务与 300 秒巡检共享数据库与仓储连接，需要统一通过仓储接口访问并预置 `forecast_id`，避免任务令牌与结果编号不一致。
- 质控与预报曾各自为政：预报直接读数据包 CSV，`events` 表只有写入方没有读取方，质控对真实预报链路形同虚设。改为经 `load_event_frame()` 收口、并把输入来源写进快照后，两条路径（入库 / 回退 CSV）在同场次上的 DC 完全一致，回归基线未受影响。
- Docker 环境限制：daemon 不可用导致只能验证 `docker compose config`，报告中明确标注未执行项与复核命令，不把静态校验冒充实机验证。

**经验教训**

- 精度达标不等于模型可识别：平坦最优下必须同时报告参数指纹、盲评结果与异参同效对照。
- 需求中的硬门禁要落到脚本（退出码）与 CI，而不是写在文档里靠人工记忆。
- 文档中的数字必须与配置、指标文件、API 契约交叉校验；本次新增 `check_docs.py` 与 `check_mermaid.py` 就是为了把“文档漂移”也纳入可自动检查的范围。
