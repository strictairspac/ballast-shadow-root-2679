# 岑砾道料·拌料站配方增量同步与交接

断网时继续使用站端手头完整配方；同一工段按签核版本顺序发送只含变动行的增量。系统模拟乱序到站、缺口等待、整版原子启用、回执丢失重试、增量清理后的整版快照追上，以及迟到旧增量的版本栅栏，并在「交接页面」显示站上在用版本和等待版本。

## 验收口径

1. **断网沿用**：网络中断或消息未到站时，不替换站端当前完整配方。
2. **签核顺序与增量**：版本号连续，增量默认只携带相对前一版有变化的配方行。
3. **乱序等待**：更高版本先到时进入缺口缓冲；缺少前版时明确报告等待版本。
4. **整版启用**：前版接通后按顺序追平缓冲链；完整配方映射构建完成后才替换引用，不把两版配方混在同一生效集合中。
5. **重试幂等**：`delivery_id` 回执和版本号共同去重；站端已换版但 ACK 丢失时，重试只返回原回执，不重复换版。
6. **整版追上**：所缺增量已清理时，用更高版本的完整快照原子追平，并清除已覆盖的缓冲缺口。
7. **旧版栅栏**：快照或更高版本生效后，迟到的旧增量/旧快照不能回退站端版本。
8. **交接可见**：第四栏「交接页面」展示 `在用版本`、`等待版本`、缓冲增量、换版次数、幂等拦截和逐条规则核对。

## 内置演练

主资料 `BR-K7-1124 / K7 工段 / B-01 拌料站` 的时间线：

| 顺序 | 演练事件 | 交接状态 |
|---:|---|---|
| 1–2 | 断网，V2 增量未到站 | 继续使用 V1 |
| 3–5 | V3 先到并等待 V2；V2 到达后接通 V2/V3 | 最终整版 V3 |
| 6–7 | V4 已启用但回执丢失，同一 `delivery_id` 重试 | 仍为 V4，只换版一次 |
| 8–10 | V6 先到、缺少 V5；V5 增量已清理，改用 V6 整版快照 | 整版追平 V6 |
| 11 | V5 旧增量迟到 | 版本栅栏拒绝，保持 V6 |
| 12–13 | V7 已签核，V8 先到 | 在用 V6，等待 V7，缓冲 V8 |

Seed 会幂等写入这份资料并生成一份已完成的 K7 批次；打开「交接页面」即可看到 `V6 / V7`，也可在「签核增量」页用默认参数重新提交。

## 演练 JSON

入口仍是 `backend/src/domain/scenario.py:run(payload, parameter, db)`。新拌料站 payload 示例：

```json
{
  "work_section": "K7 工段",
  "station_code": "B-01 拌料站",
  "initial_version": 1,
  "online": true,
  "recipes": [
    {"recipe": "BR-051", "fine_bp": 2500, "coarse_bp": 7500}
  ],
  "messages": [
    {"op": "network", "online": false},
    {"op": "delta", "delivery_id": "D2", "version": 2, "base_version": 1,
     "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}],
     "delivered": false},
    {"op": "network", "online": true},
    {"op": "delta", "delivery_id": "D3", "version": 3, "base_version": 2,
     "changes": [{"recipe": "BR-052", "fine_bp": 3200, "coarse_bp": 6800}]},
    {"op": "delta", "delivery_id": "D2", "version": 2, "base_version": 1,
     "changes": [{"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300}]},
    {"op": "retry", "delivery_id": "D4"}
  ]
}
```

支持的事件：

- `{"op":"network","online":true|false}`，也支持 `outage`、`restore`。
- `{"op":"delta","version":N,"base_version":N-1,"changes":[...]}`。
- `{"op":"snapshot","version":N,"recipes":[...]}`，`recipes` 必须是该版完整配方。
- `{"op":"retry","delivery_id":"..."}`。
- `{"op":"purge","version":N}` 或 `{"op":"purge","versions":[...]}`。
- `{"op":"sign","version":N,"signed_by":"..."}`。

每条配方的细料、粗料均为非负整数基点，总和固定为 `10000`。结果中的 `handover` 对象包含 `active_version_label`、`waiting_version_label`、缓冲版本和规则核对，前端交接卡片直接渲染这些字段。

旧的影子分页 payload（含 `keep_baseline` 或 `revise/release_baseline` 事件）仍由 `run_pager` 兼容执行。

## 启动

```sh
cp -n .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
```

打开 <http://localhost:18310>。OpenAPI 在 <http://localhost:19310/docs>，数据库映射到本机 17810。所有暴露端口只绑定回环地址。Compose 启动 frontend、backend、worker、db、redis，各自通过健康探针检查。任务状态及导出内容以数据库中的证据为准。

首次启动时幂等载入演示数据和 K7 已完成批次。手动载入可运行 `docker compose exec -T backend python -m scripts.seed_demo`。常规停止可用 `docker compose down`；验收环境清理才加 `-v`，它会删除本项目的数据卷。

## 角色与交接

演示账号共用口令 `Demo-DbWorkbench-2026`。

| 登录名 | 角色 | 可执行操作 |
|---|---|---|
| operator | 资料操作员 | 登记业务资料、设置演练参数、提交、查看和下载结果 |
| reviewer | 业务复核员 | 查看执行证据、签署单次复核、下载交接单 |
| viewer | 只读观察员 | 查看资料、执行结果及审计，下载证据 |

选用「BR-K7-1124 / K7 段」对应的演示资料，保存一份复演资料，再以默认参数 5 提交。worker 保存结果摘要、业务明细、交接状态和 SHA-256。复核员登录后在「交接页面」签署。

## 开发说明

| 部分 | 实现 |
|---|---|
| 前端 | 原生 HTML、CSS、JavaScript ES Modules、Nginx |
| 后端 | Python 3.11、FastAPI、SQLAlchemy、JWT |
| 数据库 | PostgreSQL 16 |
| 后台执行 | Redis 通知、数据库持久任务队列和行锁、Python worker |

核心纯状态机在 `backend/src/domain/station.py`，演练组装在 `backend/src/domain/sync_scenario.py`，业务入口和演示配置在 `backend/src/domain/scenario.py`。前端交接卡片在 `frontend/src/components/common/handover.js`，第四栏路由为 `#handover`（保留 `#evidence` 别名）。

后端单元测试可在 `backend/` 下运行：

```sh
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

`COMPOSE_PROJECT_NAME` 设置栈名，`FRONTEND_PORT`、`BACKEND_PORT`、`DB_PORT` 设置端口。通过 `DB_PASSWORD`、`JWT_SECRET`、`DEMO_PASSWORD` 配置本地凭据。设置 `SEED_DEMO=false` 可关闭演示数据载入。
