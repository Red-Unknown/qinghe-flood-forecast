# 青河流域洪水预报系统 运维手册

适用对象：课程项目演示环境与单机值班环境。本手册只描述现有能力，不假设微服务、高可用集群或异地容灾。

系统真实规模（请按此评估风险）：6 个雨量站（青岭、石林、溪口、龙潭、白沙、梅溪）、1 个出口水文站（青河水文站）、4 场洪水事件（event1～event4，其中 event1～3 率定、event4 检验）、单个 SQLite 文件库。全部组件运行在一台主机、一个容器进程内；没有消息队列、没有副本、没有自动故障转移。容器崩溃期间不提供服务，恢复依赖 `restart: unless-stopped` 与人工巡检。

---

## 1. 系统部署与启停 SOP

### 1.1 前置条件

- Docker 20+ 且安装 Compose 插件：`docker --version`、`docker compose version` 能正常输出。
- Docker daemon 正在运行：`docker info` 不报 `Cannot connect to the Docker daemon`。
- 本机 8000 端口未被占用。
- 构建上下文需包含 `requirements.txt`、`src/`、`configs/`、`params/` 和 `青河流域数据包-学生版/`（预报读取其中的 `events_index.csv` 与 `events/*.csv`）。这些数据已随仓库提交，由 `COPY . .` 进入镜像。

### 1.2 标准启停命令

在项目根目录执行：

```bash
# 构建并后台启动（首次构建或代码/依赖变更后执行）
docker compose up -d --build

# 查看服务状态与健康状态
docker compose ps

# 跟踪 API 日志（Ctrl+C 退出日志跟踪，不会停止容器）
docker compose logs -f api

# 停止并移除容器/网络；命名卷默认保留
docker compose down
```

说明：

- `docker compose down` **不会**删除命名卷 `qinghe-data`、`qinghe-figures`；数据库、快照、图表仍在卷中。只有显式执行 `docker compose down --volumes` 才会清空数据，不要误用。
- `docker compose restart api` 只重启进程，不重新构建；修改代码后必须用 `up -d --build`。
- `restart: unless-stopped` 表示除人工 stop 外，容器退出会自动拉起；它不能替代健康检查与值班巡检。

### 1.3 卷与持久化

| 卷名（完整名） | 挂载点 | 内容 |
|---|---|---|
| `qinghe_qinghe-data` | `/app/data` | `db/qinghe.db`、`snapshots/<forecast_id>/`、`exports/` |
| `qinghe_qinghe-figures` | `/app/figures` | 运行期生成的图表文件 |

镜像内不烘入宿主数据库与快照：宿主 `data/db/qinghe.db` 可能含 Windows 绝对路径的快照记录，带入 Linux 容器会导致结果读回失败。容器首次启动会由 `open_repository()` 自动建库建表，此时卷内是空库，属正常现象。需要演示历史数据时，用第 2 节恢复流程导入。

依赖包与只读数据源在镜像内，不随卷变化；新增参数文件需重新构建镜像（或临时用 `volumes` 绑定挂载覆盖路径）。

### 1.4 `/health` 探活

Compose 健康探活每 30 秒执行一次（超时 5 秒、连续 5 次失败才判定 unhealthy、启动后 15 秒开始）。slim 镜像不含 `curl`，因此使用 Python 标准库：

```bash
docker compose exec api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=3).read().decode())"
```

正常响应示例（HTTP 200，2026-12-30 真机 Docker 实测）：

```json
{"status":"ok","version":"1.0.0","db":"ok","ts":"2026-12-30T14:26:05.174354+08:00"}
```

`db` 为 `error` 表示 SQLite 打开或查询失败；进程无法连接时 `urlopen` 抛异常，对应 healthcheck 失败计数增加。

### 1.4.1 可选环境变量（O2 预警推送）

- `QINGHE_ALERT_WEBHOOK`：外部预警 Webhook 接收地址（HTTP POST JSON）。未配置时系统自动将 `webhook` 通道记为 `skipped`，但站内日志通道 `inbox_log` 仍会正常落库到 `alert_notifications` 表，不会阻塞预报。
- `QINGHE_SIGN_KEY`：预报快照 HMAC-SHA256 签名密钥，未设置时回退到 `configs/mechanics.yaml` 中的本地开发默认密钥。

### 1.4.2 独立模型服务拆分部署（可选双容器模式）

默认 `compose.yaml` 为单容器一体化部署。如需将模型计算服务独立部署，叠加 `compose.split.yaml` 即可启动 `api`（8000）与 `model`（8001）两个容器：

```bash
docker compose -f compose.yaml -f compose.split.yaml up -d --build
```

拆分模式下，`api` 通过环境变量 `QINGHE_MODEL_SERVICE_URL=http://model:8001` 远程调用 `POST /simulate`；若 `model` 服务不可达，对应预报任务会落库 `status="failed"` 并记录错误详情。

### 1.5 已知限制

**容器以非 root 用户（uid 10001，`appuser`）运行**，只对 `/app` 与两个数据卷有写权限。命名卷首次创建时会从镜像继承目录属主，因此新卷直接可用；**若沿用旧版本（root 运行）创建的卷，卷内属主仍是 root，服务会因无法建库把 `/health` 报成 `db=error`**，处理方式二选一：

```bash
# 方式一：重建卷（会清空历史数据，先做第 2 节备份）
docker compose down --volumes && docker compose up -d --build

# 方式二：保留数据，仅修正属主
docker compose run --rm --user root api chown -R 10001:10001 /app/data /app/figures
```

`python:3.12-slim` 不含中文字体。应用会把 matplotlib 字体回退到 DejaVu Sans，PNG/SVG 图仍能生成，但中文标题、图例、轴标签可能显示为方框。这是有意为之：不向镜像安装字体，避免镜像膨胀。如需中文标注，请在宿主/local 环境渲染，或自行在镜像内安装 CJK 字体后重建（超出本手册范围）。

---

## 2. 数据与快照备份恢复

### 2.1 需要保护的内容

1. `data/db/qinghe.db`：单文件 SQLite，保存原始报文 `raw_events`、事件、方案、预报、快照登记、审计日志 `audit_log`、告警 `alerts`。`raw_events` 与 `audit_log` 有数据库触发器强制 append-only，任何 `UPDATE`/`DELETE` 都会被中止。
2. `data/snapshots/<forecast_id>/`：每场预报的“五件套”，共 5 个文件：
   - `input.csv`（输入数据，`utf-8-sig`）
   - `initial_state.json`（初始状态）
   - `manifest.json`（方案、参数/配置 SHA256、操作人、时间、Python 版本、requirements 指纹）
   - `result.json`（过程线、指标、预警）
   - `signature.txt`（HMAC 签名，用于重放一致性校验）
3. `params/qinghe/*.yaml`、`configs/*.yaml`：在镜像内，随代码版本管理，不需要按日备份。

### 2.2 备份

宿主机器安装了 sqlite3 CLI 时，可做在线一致性备份：

```bash
cd data/db
sqlite3 qinghe.db ".backup 'backup.db'"
```

容器内没有 sqlite3 CLI，用 Python 标准库 `sqlite3.Connection.backup()`（推荐，可在服务运行时执行）：

```bash
docker compose exec api python -c "import sqlite3;s=sqlite3.connect('/app/data/db/qinghe.db');d=sqlite3.connect('/tmp/qinghe-backup.db');s.backup(d);d.close();s.close()"
docker compose cp api:/tmp/qinghe-backup.db ./qinghe-backup.db
```

快照目录整体拷贝：

```bash
docker compose cp api:/app/data/snapshots ./snapshots-backup
```

或直接备份整个数据卷（需先停服以保证一致性）：

```bash
docker compose down
docker run --rm -v qinghe_qinghe-data:/data -v "$PWD":/backup alpine sh -c "cp -a /data/. /backup/data-backup/"
docker compose up -d
```

备份频率按演示强度自定；正式值班建议每日一次数据库备份，重大预报后立即备份对应快照目录。备份文件不要放在被挂载的卷内。

### 2.3 恢复步骤

按顺序执行，禁止在运行中直接覆盖数据库文件：

1. 停服：`docker compose down`（确认容器已停止）。
2. 替换数据库：把备份文件复制回卷。最简单方式是临时挂载卷：

   ```bash
   docker run --rm -v qinghe_qinghe-data:/data -v "$PWD":/backup alpine sh -c "cp /backup/qinghe-backup.db /data/db/qinghe.db"
   ```

   若同时恢复快照，把备份的 `<forecast_id>` 目录复制回 `/app/data/snapshots/` 对应位置。
3. 起服：`docker compose up -d --build`，等待 `docker compose ps` 显示 healthy。
4. replay 校验：对每个恢复的预报执行重放，确认签名与结果一致：

   ```bash
   curl -X POST http://localhost:8000/api/v1/forecasts/<forecast_id>/replay
   # 或（容器内无 curl 时用 Python）
   docker compose exec api python -c "import urllib.request;print(urllib.request.urlopen(urllib.request.Request('http://localhost:8000/api/v1/forecasts/<forecast_id>/replay',data=b'',method='POST')).read().decode())"
   ```

   返回中 `identical` 必须为 `true`（同时关注 `max_abs_diff` 是否接近 0）；若为假，说明数据库登记、快照文件或参数文件不匹配，停止对外使用该预报并回滚备份。
5. 人工复核指标与告警：抽查 `dc`、`rmse`、`warnings`，确认与备份时一致。

---

## 3. 常见故障应急处置

### 3.1 数据断报 / 质控拦截

现象：预报失败，或 400 响应中带“数据校验未通过，共 N 处问题”。

质控（`src/ingestion/qc.py`）检查 6 类问题，记录在 `raw_events.issues_json`：

| 类型 | 含义 |
|---|---|
| `missing` | 缺测（空值或缺测标记 -999） |
| `negative` | 负值（物理不可能） |
| `unordered` | 时间无法解析或未严格递增 |
| `interval` | 时段间隔不是 6 小时 |
| `thiessen` | 泰森重算面雨量与给定列偏差超 0.2 mm |
| `duplicate` | 时间重复 |

严格模式下，除“短时缺测插补成功”外，任何问题都会拒绝入库。插补只允许连续不超过 2 个时段、且两端都有有效值；插补后的单元格在 `events.quality_flag=1`，其余为 0。

查看最近问题（容器内）：

```bash
docker compose exec api python -c "import sqlite3,json;c=sqlite3.connect('/app/data/db/qinghe.db');rows=c.execute('select event_id,issues_json from raw_events order by id desc limit 5').fetchall();[print(e,json.loads(j or '[]')) for e,j in rows]"
```

被拒收的报文不会丢：`raw_events` 先追加留档，400 的 detail 里带 `raw_id`，可用下面的语句直接取回原文与问题清单：

```bash
docker compose exec api python -c "import sqlite3,json;c=sqlite3.connect('/app/data/db/qinghe.db');r=c.execute('select source_uri,payload_text,issues_json from raw_events order by id desc limit 1').fetchone();print(r[0]);print(r[2])"
```

处置：按 `issues` 的 `row`/`column`/`message` 定位原始 CSV；数据源 `青河流域数据包-学生版/` 是只读原始资料，**不要直接改写**。用摄取接口提交修正后的 CSV（`POST /api/v1/ingest`，`csv_path` 为容器内可读路径），或修正后重新构建镜像。缺测比例升高列入 P2 巡检。

补充两条入库语义（排障时必须知道）：

- **重新摄取同一 `event_id` 会整体替换 `events` 中的该场次**，不是追加。历史上"重复导入导致一场 80 行"的隐患已由这条语义消除；`raw_events` 仍按提交次数追加，用于追溯每次提交。
- 临时排查可显式传 `"strict": false`：问题行被剔除、其余行入库，回执的 `issues` 会列出全部问题；**排查完务必用 `strict: true` 重新摄取**恢复干净数据；否则残缺时间轴会让预报记为 `status=failed`，`error` 里直接给出断档行号（如“第 6 行与上一时段间隔 12 小时”），不会再算出看起来正常、实际错位的过程线。

### 3.2 模型服务异常（500 / 预报 failed）

现象：接口 500，或预报记录 `status=failed`，`error` 有内容（失败原因写入 `warnings_json`）。

处置顺序：

1. 看日志：`docker compose logs --tail 200 api`。
2. 看失败详情：`GET /api/v1/forecasts/<forecast_id>`，读取 `status`、`error`。
3. 核对依赖：参数文件 `params/qinghe/calib-v1.yaml`、流域配置 `configs/basin.yaml`、数据源事件文件是否齐全（被 `.dockerignore` 误排除时重建镜像即可发现）。
4. 修复后重跑预报，并对已有成功预报执行 replay 校验，确认没有污染快照登记。

### 3.3 异步任务补跑、UC5 自动巡检与自主定时起报

后台调度器（`src/service/scheduler.py`）由 `configs/mechanics.yaml` 的 `scheduler` 段统一配置，包含三类独立任务：

1. **queued 补跑（`queued_scan_seconds: 300`）**：每 300 秒巡检 `status='queued'` 的遗留异步预报任务并复用原编号补跑。
2. **UC5 自动质量巡检（`qc_patrol_seconds: 300`）**：扫描 `data/incoming/*.csv`，合格批次自动入库并移至 `processed/`；异常批次隔离至 `data/quarantine/`、保留 `raw_events` 并立即写入 P1 告警与站内回执（满足异常 5 分钟内告警）。巡检台账落库 `qc_patrol_runs`，支持通过 `POST /api/v1/qc/patrol` 手动触发、`GET /api/v1/qc/patrols` 查询历史。
3. **自主定时起报（`scheduled_forecast_seconds`、`scheduled_event_id`）**：无需预置 `queued` 行，默认周期为 0（演示期手动按需通过 `POST /api/v1/scheduler/trigger` 触发），设为正整数后按周期对指定场次使用当前激活方案起报并记审计。

排查排队任务：

```bash
# API 查询排队任务
curl "http://localhost:8000/api/v1/forecasts?status=queued"
# 或直接查库
docker compose exec api python -c "import sqlite3;c=sqlite3.connect('/app/data/db/qinghe.db');print(c.execute(\"select forecast_id,event_id,created_at from forecasts where status='queued'\").fetchall())"
```

处置：确认 `created_at` 距当前已超过 300 秒仍为 queued，先查日志中 `巡检 queued 预报时发生异常` 或 `巡检预报失败`；修复原因后可 `docker compose restart api` 触发新一轮巡检。单进程单线程调度，重试会重新计算并覆盖同一预报编号，不会生成重复编号。

---

## 4. 告警分级规范

阈值来自 `configs/basin.yaml` 的 `business` 段：`warning_flow: 500.0`、`guarantee_flow: 900.0`，单位 m³/s。预报结果中的 `warnings` 列表与 `alerts` 表记录越限事实；以下分级是值班响应约定。

| 级别 | 触发条件 | 响应时限与动作 |
|---|---|---|
| **P0** | 预报或实测流量达到/超过保证流量 900 m³/s；或 `/health` 连续多次探活失败（服务不可用） | 立即响应。电话通知值班负责人；核对过程线与站点数据；必要时启动人工预报与对外通报流程；服务不可用时先恢复容器再排查根因。 |
| **P1** | 流量达到/超过警戒流量 500 m³/s；质控大面积拦截（多个站点/多个时段的 missing、negative、unordered 等）；replay 校验不一致 | 30 分钟内响应。复核数据来源与方案参数，确认预报是否可对外使用；replay 不一致立即停止使用该结果并回滚备份。 |
| **P2** | 插补比例明显升高（`quality_flag=1` 行数占比上升）；磁盘使用率高；单场 DC 较基线下降超过 0.01 | 工作日处理。登记趋势，检查数据质量与参数漂移，安排复算；磁盘高时清理旧导出/快照备份（先确认已备份）。 |

补充约定：

- 分级按“就高不就低”：同时满足多条时取最高级别。
- 900/500 两个数值只以 `configs/basin.yaml` 为准；配置变更后须同步更新本节，禁止在代码或手册里另写死一套阈值。
- 本系统没有自动短信/电话推送；告警需要值班人员从 `warnings`、`alerts` 表和 `/health` 主动发现。

---

## 5. 参数方案切换（热切换）

方案保存在 SQLite 的 `schemes` 表，激活方案由 `active=1` 标识。切换通过 API 完成，**无需重启容器**。

查看现有方案：

```bash
curl http://localhost:8000/api/v1/schemes
```

新增或更新方案并可选立即激活（`activate: true`）：

```bash
curl -X POST http://localhost:8000/api/v1/schemes \
  -H 'Content-Type: application/json' \
  -d '{
        "scheme_id": "calib-v1-alt",
        "model_version": "xaj-v2-linear-reservoir",
        "param_version": "params/qinghe/calib-v1-alt.yaml",
        "basin_config": "configs/basin.yaml",
        "activate": true
      }'
```

单独激活已有方案：

```bash
curl -X POST http://localhost:8000/api/v1/schemes/calib-v1-alt/activate
```

要点：

- `param_version` 是参数文件路径，例如 `params/qinghe/calib-v1.yaml`、`params/qinghe/calib-v1-alt.yaml`；路径相对于项目根目录（容器内 `/app`），必须真实存在，否则预报会失败。
- `basin_config` 通常为 `configs/basin.yaml`。
- 未显式传 `scheme_id` 创建预报时，使用当前激活方案；显式传 `scheme_id` 则按指定方案计算，不改变激活状态。
- 方案切换只影响之后的预报；已生成的快照固化了参数 SHA256，不会因切换而改变。旧结果重放仍按快照登记的参数执行，因此 replay 一致性校验仍然有效。
- 镜像内的参数文件在构建时固化；若要引入全新参数文件，需要把文件加入仓库后重新 `docker compose up -d --build`。

---

## 6. 本地开发（非 Docker）

环境：Python 3.12，设置 UTF-8 模式避免中文输出乱码（Windows PowerShell / CMD 同样适用）。

```bash
# Windows CMD
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

# Windows PowerShell
$env:PYTHONUTF8="1"
$env:PYTHONIOENCODING="utf-8"
```

依赖（开发/测试额外依赖见 `requirements-dev.txt`）：

```bash
pip install -r requirements.txt -r requirements-dev.txt
```

启动 API（本地代码热重载）：

```bash
uvicorn src.api.app:app --reload --host 127.0.0.1 --port 8000
```

测试（命令来自 `docs/testing.md`，在项目根目录执行）：

```bash
python -m pytest tests/unit -q
python -m pytest tests/contract -q
python -m pytest tests/e2e -q
python -m ruff check .
python scripts/check_event4_isolation.py
```

本地开发直接读写宿主 `data/`、`figures/`，不走容器卷。注意宿主数据库中的快照路径为 Windows 绝对路径，与容器内不一致；不要把本地库直接拷进容器长期使用（见第 2 节）。
