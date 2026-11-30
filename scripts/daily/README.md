# 每日定时链路（crontab 入口）

这里是**入库**的定时任务包装脚本。`data/runtime/*.sh` 因 `.gitignore` 里的 `/data/`
不在版本控制内，所以真实逻辑放在这里，`data/runtime/` 下只保留一行 `exec` 的兼容
shim，crontab 不需要改。

| 脚本 | 时点（周一~五） | 作用 |
| --- | --- | --- |
| `screening_daily.sh` | 18:10 | 筛选快照 Top-N（momentum_quality / shrink_pullback / dual_low） |
| `warm_daily.sh` | 18:40 | 历史缓存补数 + K 线/业绩缓存预热（为矩阵加速） |
| `structure_scan_daily.sh` | 19:00 | 上涨结构扫描（`--min-up-ratio 58`）+ 保留票五段式快照 |
| `matrix_daily.sh` | 19:05 | 个人策略矩阵 + 后置同步 + 工作台 30+ 步后处理 |

安装（本机 crontab）：

```cron
10 18 * * 1-5 bash /home/wen/myfile/code/daily_stock_analysis/scripts/daily/screening_daily.sh
40 18 * * 1-5 bash /home/wen/myfile/code/daily_stock_analysis/scripts/daily/warm_daily.sh
0  19 * * 1-5 bash /home/wen/myfile/code/daily_stock_analysis/scripts/daily/structure_scan_daily.sh
5  19 * * 1-5 bash /home/wen/myfile/code/daily_stock_analysis/scripts/daily/matrix_daily.sh
30 17 * * 5  bash /home/wen/myfile/code/daily_stock_analysis/scripts/run_etf_flow_weekly.sh
```

## 约定

- 脚本自己 `cd` 到仓库根（按 `BASH_SOURCE` 推导），不写死绝对路径；解释器按
  `.venv-linux` → `.venv` → `python3` 依次回落。
- 每个脚本的 `done` 行必须带 `exit=<rc>`，退出码取「第一个失败步骤」；cron 与
  `data/run_logs/*.log` 都按这个值判断成败。
- 后处理的具体步骤与顺序在 `scripts/run_workbench_postprocess.sh` 里维护，不在
  这里重复。
- 迁移记录：2026-11-30 从 `data/runtime/` 移入本目录，旧文件备份在
  `data/runtime/backup/*.sh.20261130`。
