# LOLRanks

未知模式玩家数据采集与离线排行榜报告。

项目由两个彻底解耦的系统组成：

- Windows 采集器：使用 WeGame 登录与对局接口，生成标准数据包。
- Linux 报告系统：导入数据包、重建 TrueSkill 排名，生成离线报告。

两个系统无需同时运行，不依赖 HTTP 或局域网服务。数据通过
`*.jsonl.ready + *.manifest.json` 交换，manifest 中包含 SHA256 校验值。

## Ubuntu 上查看样例

项目默认没有运行时依赖。Python 3.10+ 即可生成测试数据和报告：

```bash
python3 -m tools.mock_collector generate sample_data/inbox \
  --areas 1,14,30 --matches 18 --queue-id 9999 --batch-id demo

python3 -m apps.leaderboard import sample_data/inbox \
  --db data/leaderboard.db --reports-dir reports --min-games 10 --top 20
```

`import` 会自动完成数据导入、排名重建和各大区报告导出。每个大区产生一个独立报告包：

```text
reports/20261221_171525_艾欧尼亚/
├── 未知模式排行榜报告.html
├── 排行榜明细.csv
├── 玩家逐场战绩.csv
└── report_manifest.json
```

HTML 是单文件离线报告，没有 API 请求、CDN 或网络依赖。可直接用
浏览器打开，也可使用“打印”导出 PDF。CSV 使用 UTF-8 BOM，可直接用
Excel 打开。

## 报告内容

离线主报告包含：

- 数据摘要：大区、数据期间、对局数、玩家数、入榜门槛。
- 数据质量：队伍/参赛人数异常、挂机、提前投降和样本不足。
- 综合榜：TrueSkill 保守分、胜率、KDA、参团率、DPM、近期状态。
- 专项榜：五维百分位热力图、五张核心指标条形图，以及按战斗、输出、
  发育、团队、状态与稳定性划分的 25 项 TOP 10 可视化榜单。
- 分析图：评分分布、输出与胜率、对局量趋势。
- 顶尖玩家：百分位雷达图和核心指标。
- 方法说明：排名规则、指标口径和跨区比较边界。

排行榜 CSV 另外包含场均击杀/死亡/助攻、伤害/经济/补刀/承伤/视野的
团队占比、伤害经济转化、KDA 与 DPM 变异系数、MVP/SVP 率、队内输出/
参团/视野第一率、稳定指数、当前连胜负和最后对局时间。

专项指标的组织方式参考了 LeagueAkari 的
[参赛者标准化字段](https://github.com/LeagueAkari/LeagueAkari/blob/47fe03d1d05299901276ca87f0cf0cb9a6819cb6/src/shared/data-adapter/match-history/participants.ts)
和[聚合分析类型](https://github.com/LeagueAkari/LeagueAkari/blob/47fe03d1d05299901276ca87f0cf0cb9a6819cb6/src/shared/data-adapter/analysis/player/types/aggregated.ts)。
这里只借鉴统计维度，没有复用它的数据接口或实现；Windows 端仍以本项目原有的
WeGame 请求边界为唯一真实数据入口。

## 报告命令

只从已有数据库重新生成报告：

```bash
python3 -m apps.leaderboard report \
  --db data/leaderboard.db --areas 艾欧尼亚,黑色玫瑰 \
  --reports-dir reports --min-games 10 --top 20 --open
```

重建全部 TrueSkill 后再生成报告：

```bash
python3 -m apps.leaderboard refresh \
  --db data/leaderboard.db --reports-dir reports --min-games 10
```

`--areas` 省略时，只为数据库中实际存在数据的大区生成报告。

## Windows 采集器

Windows 端需要额外依赖：

```powershell
py -m pip install -r requirements-collector.txt
```

首次捕获 Cookie：

```powershell
py -m apps.collector_wegame capture-cookies --output cookies.json
```

采集目标模式并导出至共享目录：

```powershell
py -m apps.collector_wegame crawl `
  --cookies cookies.json `
  --areas 艾欧尼亚,黑色玫瑰 `
  --queue-id <真实的未知模式QueueID> `
  --output D:\LOLRanksExchange\inbox
```

`queue-id=9999` 仅是 Mock 数据的测试占位值，不是对真实未知模式的结论。

## 目录结构

```text
apps/
├── collector_wegame/   # Windows 采集系统
└── leaderboard/       # Linux 导入、评分与离线报告
contracts/             # 跨系统数据协议和 29 个大区
tools/mock_collector/  # 与真实采集器同协议的测试数据
tests/                 # 协议、适配、导入、排名和报告测试
```

## 排名原则

- 玩家主键是 `(area_id, player_id)`，不是昵称。
- 对局主键是 `(area_id, match_id)`。
- TrueSkill 只使用队伍组成和胜负，主榜使用 `mu - 3 * sigma`。
- KDA、伤害、经济和视野是解释指标，不修正主评分。
- 不同大区独立评分，不直接形成跨区绝对排名。
- `ratings` 和 `rating_history` 可由导入的对局完整重建。

## 验证

```bash
python3 -m compileall -q apps contracts tools tests
python3 -m unittest discover -s tests -v
```
