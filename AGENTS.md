# AGENTS.md

## 产品边界

项目只复用原工程的 WeGame 登录与数据请求边界。不得恢复单用户历史报告、
心理分析、日历、旧 GUI 或旧导出模式。

产品是两个独立系统：

- `apps/collector_wegame`：Windows + WeGame 数据采集器。
- `apps/leaderboard`：Linux 数据导入、TrueSkill 重建与离线报告导出。

Linux 端不提供 HTTP 服务、在线排行榜或前端 API。产品输出是可移交的
HTML + CSV + manifest 报告包。

## 模块

| 路径 | 职责 |
|---|---|
| `contracts/models.py` | 版本化的对局与参赛者数据契约 |
| `contracts/batch.py` | JSONL ready 数据包的原子写入、校验与读取 |
| `contracts/areas.py` | 29 个大区与多选解析 |
| `apps/collector_wegame/wegame.py` | 保留的底层 WeGame 请求 |
| `apps/collector_wegame/source.py` | WeGame 响应到共享契约的适配 |
| `apps/collector_wegame/crawler.py` | 只沿目标模式对局扩散的 BFS |
| `apps/collector_wegame/state.py` | Windows 采集状态与待导出数据 |
| `apps/leaderboard/importer.py` | 校验、幂等导入和归档 |
| `apps/leaderboard/database.py` | Linux 标准化 SQLite 存储 |
| `apps/leaderboard/ranking.py` | TrueSkill 与独立表现指标 |
| `apps/leaderboard/report.py` | 自包含 HTML、CSV 与 manifest 报告包 |
| `tools/mock_collector` | 不请求 WeGame 的确定性测试数据 |

## 不变量

- 玩家主键是 `(area_id, player_id)`，不是昵称。
- 对局主键是 `(area_id, match_id)`。
- Windows 与 Linux 只通过 `contracts` 中的数据包协议交换。
- 测试不得发起真实 WeGame 请求。
- TrueSkill 主评分只用队伍与胜负；表现指标不得修正主评分。
- `ratings` 和 `rating_history` 必须能从 `matches + participants` 完全重建。
- 重复采集或导入同一份数据不得重复计数。
- 报告必须离线可读，不得依赖 API、CDN 或外部网络资源。
- `queue_id=9999` 是 Mock 占位值，不是真实模式结论。

## 验证命令

```bash
python3 -m compileall -q apps contracts tools tests
python3 -m unittest discover -s tests -v
python3 -m tools.mock_collector generate sample_data/inbox --batch-id demo
python3 -m apps.leaderboard import sample_data/inbox --db data/leaderboard.db --reports-dir reports
```
