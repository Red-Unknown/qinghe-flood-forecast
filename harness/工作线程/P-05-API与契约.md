# P-05：API 与契约

## 元信息

- 状态：完成
- 负责人：集成方
- 创建日期：2026-11-24
- 最近核对：2026-11-24
- 验收入口：验收：pytest tests/contract -q；GET /health 返回 200。

## 背景

系统需通过统一 RESTful 接口对外提供能力，且 OpenAPI 与实际路由必须一致。

## 目标

- FastAPI 路由 M1~M5、角色校验签发、docs/openapi.yaml 与 app.openapi() 对齐。

## 非目标

- 不修改 `青河流域数据包-学生版/` 中的任何原始数据。

## 已确认决定

| 决定 | 理由 | 证据或确认来源 | 日期 |
|---|---|---|---|
| 率定仅用 event1~3，event4 盲测 | 防止数据泄露 | configs/basin.yaml events 白名单 | 2026-11-24 |
| 地表汇流用线性水库 | 数据包 v2 已改 | xaj_model.py route() | 2026-11-24 |

## 当前已验证事实

| 事实 | 证据位置 | 验证方式/结果 | 核对日期 |
|---|---|---|---|
| 工作区初始仅有数据包目录 | 文件系统 | git status | 2026-11-24 |
| Harness 守门可用 | harness/check_workbench.py | 退出码 0 | 2026-11-24 |

| 14 业务路由；openapi.yaml 12 路径/14 操作与 app.openapi() 对齐；异步编号缺陷已修复 | src/api/app.py, docs/openapi.yaml | scripts/check_openapi.py exit 0 | 2026-11-24 |

## 活动 W

| W | 负责人 | 范围 | 状态 |
|---|---|---|---|
| 无 | — | 见 W 文件 | — |

## 假设与待验证

- 差分进化可在 16 维参考范围内收敛到 event4 DC>=0.85（待 M1 验证）。

## 未解决问题

- 无。

## 验收条件

- [ ] 行为条件：契约测试全绿；check_openapi.py 通过。
- [ ] 验证入口：验收：pytest tests/contract -q；GET /health 返回 200。
- [ ] 回归范围：相关 pytest 子集与全量回归。
