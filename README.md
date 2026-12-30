# 青河流域洪水预报系统

河海大学《软件工程》课程大作业 · 一期引擎率定 + 二期完整系统交付 · GitHub：<https://github.com/Red-Unknown/qinghe-flood-forecast>

## 项目概述

本系统面向虚构的青河流域（教学数据）构建新安江模型洪水预报引擎与单机 Web 服务。流域面积 2000 km²，出口为青河水文站，设 6 个雨量站（青岭 0.22、石林 0.18、溪口 0.15、龙潭 0.17、白沙 0.13、梅溪 0.15，括号中为泰森权重）、1 个水文站；数据集含 4 场历史洪水（event1～event4），每场 40 个时段、时段长 Δt = 6 h。一期实现 16 参数、7 状态的三层蒸散发—蓄满产流—三水源划分—线性水库汇流与马斯京根演算，并用 event1～3 率定、event4 一次性盲评（DC = 0.999053 ≥ 0.85）。二期交付 FastAPI 服务、SQLite 仓储、方案管理、签发/快照/重放/审计闭环。业务阈值为警戒流量 500 m³/s、保证流量 900 m³/s。**真实规模是单机单进程、单 SQLite 文件、4 × 40 行数据；不宣称高并发、分布式或微服务。**

## 系统分层架构图

```mermaid
flowchart TD
    L1[L1 数据接入与质控]
    L2[L2 仓储层 SQLite]
    L3[L3 模型服务]
    L4[L4 应用层]
    L5[L5 FastAPI 与导出]
    L1 -->|原始 CSV 与六类质控| L2
    L2 -->|场次数据与方案| L3
    L3 -->|过程线 指标 告警| L4
    L4 -->|预报结果 快照登记| L5
    L5 -->|签发 重放 审计查询| L4
    L5 -->|过程线 PNG SVG 与 JSON 导出| 用户
```

五层职责：接入层解析 `utf-8-sig` 原始 CSV 并做缺测/负值/乱序/间隔/泰森/重复六类质控；仓储层用接口抽象隔离单文件 SQLite；模型服务层调用纯函数核心并管理快照；应用层编排预报、方案、签发、重放、审计以及实时校正（O1）、预警推送（O2）与集合预报（O3）；最外层以 FastAPI 暴露 21 个操作、导出 PNG/SVG/JSON，并在 `/` 托管离线 Web 值班工作台（O4）。

## 目录结构说明

```text
README.md                     项目入口：概述、架构、运行与交付物清单
docs/
  ASSIGNMENT_REQUIREMENTS.md  课程大作业要求、PPT 原文与授课原话逐条对照
  SRS.md                      软件需求规格说明（UC1~UC5、外部接口、DFD、数据字典）
  REPORT.md                   实践总结报告（率定检验、异参同效、CI 与复盘）
  openapi.yaml                OpenAPI 3.0.3 契约：12 paths / 14 operations（冻结）
  OPS_MANUAL.md               运维手册：部署、备份恢复、告警分级、故障处置
  architecture.md             架构侦察与并行施工规范
  engineering.md              环境与文本编码规范
  testing.md                  测试与验收规范
figures/
  hydrographs.png/.svg        四场洪水实测与模拟过程线
  metrics_table.csv           四场 DC/RMSE/峰值误差/峰现时差
  metrics.json                指标与参数指纹（机读）
  sensitivity.csv/.png        ±10% 参数敏感性结果
  equifinality.csv/.png       异参同效两组参数与盲评对比
src/
  core/                       9 个纯函数模块：蒸散发、产流、水源划分、汇流、
                              模拟主循环、水量平衡、指标、类型、配置
  ingestion/                  读取器、质控、泰森权重
  repository/                 SQLite 连接、仓储实现、schema.sql（幂等建表）
  service/                    预报、输入装配、方案、摄取、签发、重放、调度、快照
  api/                        FastAPI app、依赖注入、Pydantic schemas
  cli/evaluate.py             检验场次一次性盲评与 0.85 硬门禁
tests/
  unit/                       纯函数、水量平衡、指标、配置、质控单测
  contract/                   API 契约测试（14 操作、请求字段与错误映射）
  e2e/                        入库→预报→查询→签发端到端
  regression/                 黄金回归（四场 DC 与参数指纹）
  test_event4_isolation.py    检验场次隔离守卫
scripts/
  calibrate.py                差分进化 + 局部精化率定
  baseline.py                 初始参数基线
  experiments.py              过程线、指标、敏感性、异参同效图表
  check_openapi.py            文档契约与 FastAPI schema 对齐校验
  check_mermaid.py            Mermaid 围栏结构静态校验
  check_docs.py               配置/指标/接口/图表交叉校验
configs/  params/qinghe/      流域与机制配置、初始/率定参数（只读冻结）
青河流域数据包-学生版/          原始观测数据，utf-8-sig，任何程序不得写入
data/                         运行期 SQLite、快照与导出（卷持久化）
.github/workflows/ci.yml      push/PR 门禁：ruff、pytest、回归、隔离、工作台
```

## Docker 一键启动

在项目根目录执行：

```bash
docker compose up -d --build
docker compose ps
```

启动后访问 `http://localhost:8000/health`，正常返回（HTTP 200）：

```json
{"status":"ok","version":"1.0.0","db":"ok","ts":"2026-11-24T22:35:10+08:00"}
```

slim 镜像无 curl，可在容器内探活：

```bash
docker compose exec api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=3).read().decode())"
```

停止服务用 `docker compose down`（不删除命名卷）；清空数据用 `docker compose down --volumes`，不要误用。

如需启用**模型服务独立部署（双容器拆分模式：`api:8000` + `model:8001`）**：

```bash
docker compose -f compose.yaml -f compose.split.yaml up -d --build
```

## 本地开发与测试

环境：Windows + Python 3.12；本机解释器 `C:/Users/11256/AppData/Local/Programs/Python/Python312/python.exe`。中文输出必须固定 UTF-8，开发/测试与 CI 保持一致。

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
uvicorn src.api.app:app --reload --port 8000
```

PowerShell 用 `$env:PYTHONUTF8="1"`、`$env:PYTHONIOENCODING="utf-8"` 替代 `set`。在 Git Bash/Linux 下用 `export PYTHONUTF8=1` 和 `export PYTHONIOENCODING=utf-8`。

质量门禁与回归：

```bash
python -m pytest tests -q                        # 86 passed
python -m ruff check .                           # All checks passed
python -m flake8 src tests --max-line-length=100 # clean
python tests/regression.py                       # 四场 DC 偏差 0.000000
python scripts/check_event4_isolation.py         # 检验场次隔离
python harness/check_workbench.py                # 工作台守门
python scripts/check_openapi.py                  # 契约对齐：18 paths / 21 ops
python scripts/check_mermaid.py                  # Mermaid 结构校验
python scripts/check_docs.py                     # 文档交叉校验
```

一期复现实验（率定白名单仅 event1～3，event4 只盲评一次）：

```bash
python scripts/baseline.py
python scripts/calibrate.py
python scripts/experiments.py
python -m src.cli.evaluate --event event4 --params params/qinghe/calib-v1.yaml --out figures/metrics.json
```

## 接口一览

完整请求/响应契约见 `docs/openapi.yaml`（OpenAPI 3.0.3，18 个路径、21 个操作；另有 `GET /` 托管离线 Web 工作台）。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/health` | 健康检查，执行 `SELECT 1` 检查 SQLite |
| POST | `/api/v1/ingest` | 场次 CSV 摄取与质控入库；默认严格模式，脏数据 400 |
| POST | `/api/v1/forecasts` | 创建预报，sync 返回 201 / async 返回 202 |
| GET | `/api/v1/forecasts/{forecast_id}` | 按编号读取完整预报与过程线 |
| GET | `/api/v1/forecasts` | 分页查询预报列表 |
| GET | `/api/v1/forecasts/{forecast_id}/hydrograph.png` | 导出过程线 PNG |
| GET | `/api/v1/forecasts/{forecast_id}/hydrograph.svg` | 导出过程线 SVG |
| GET | `/api/v1/forecasts/{forecast_id}/result.json` | 读取快照 result.json |
| GET | `/api/v1/schemes` | 列出预报方案 |
| POST | `/api/v1/schemes` | 新增或更新预报方案 |
| POST | `/api/v1/schemes/{scheme_id}/activate` | 激活指定方案，无需重启 |
| POST | `/api/v1/forecasts/{forecast_id}/issue` | 签发预报，validator/admin 之外 403 |
| POST | `/api/v1/forecasts/{forecast_id}/replay` | 重放并校验一致性与签名 |
| GET | `/api/v1/forecasts/{forecast_id}/audit` | 读取该预报的审计日志 |
| POST | `/api/v1/corrections/run` | O1 实时滚动校正（严格因果状态反馈） |
| GET | `/api/v1/alerts` | O2 查询超警记录与推送回执 |
| POST | `/api/v1/alerts/{forecast_id}/notify` | O2 手动补发或测试预警 Webhook 推送 |
| POST | `/api/v1/ensembles` | O3 并行演算 15 个降雨情景集合预报 |
| GET | `/api/v1/ensembles` | O3 列出历史集合预报记录 |
| GET | `/api/v1/ensembles/{ensemble_id}` | O3 按编号读取集合预报完整结果 |
| GET | `/api/v1/ensembles/{ensemble_id}/fan.png` | O3 渲染集合预报置信区间扇形图 PNG |
| GET | `/api/v1/forecasts/compare` | M3 跨方案过程线对齐对比 JSON |
| GET | `/api/v1/forecasts/compare.png` | M3 跨方案过程线叠图 PNG |
| DELETE | `/api/v1/schemes/{scheme_id}` | M4 归档（逻辑删除）非激活方案，保留历史回放 |
| POST | `/api/v1/qc/patrol` | UC5 触发自动数据质量巡检（异常隔离与 5 分钟内告警） |
| GET | `/api/v1/qc/patrols` | UC5 查询历史自动质量巡检记录 |
| POST | `/api/v1/scheduler/trigger` | M2 触发一次自主定时起报 |
| GET | `/` | O4 预报值班工作台单页 Web 界面（离线无外部 CDN） |

## 交付物清单

- 文档：`README.md`、`docs/ASSIGNMENT_REQUIREMENTS.md`、`docs/SRS.md`、`docs/REPORT.md`、`docs/openapi.yaml`、`docs/OPS_MANUAL.md`。
- 图表：`figures/hydrographs.png`、`figures/hydrographs.svg`、`figures/metrics_table.csv`、`figures/metrics.json`、`figures/sensitivity.csv`、`figures/sensitivity.png`、`figures/equifinality.csv`、`figures/equifinality.png`。
- 测试：49 个单元测试、11 个契约/端到端测试、黄金回归、检验场次隔离守卫；CI 在 push/PR 上执行全部门禁。
- 守门脚本：`scripts/check_openapi.py`、`scripts/check_mermaid.py`、`scripts/check_docs.py`，均以退出码 0 为通过。

## 免责声明

青河流域、6 站雨量、4 场洪水及其流量过程均为课程虚拟教学数据，不代表任何真实流域、真实水文情势或真实防汛决策依据。参数率定结果仅用于课堂演示与工程练习，禁止用于实际防汛调度或对外发布。
