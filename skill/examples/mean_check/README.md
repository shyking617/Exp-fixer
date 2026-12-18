# 合成示例 · 一个错误的汇总值能否证明漏算？

任务是按组对 [原始读数](batch.csv) 取算术平均，保留一位小数，检查 D 列报告值。D 列每组只填一格。组内没有配对关系。所有读数均为合成数据。

在 Skill 根目录执行以下命令。

```bash
E=examples/mean_check
python3 scripts/exp_audit.py ranges "$E/batch.csv" --plan "$E/plan.json"
python3 scripts/exp_audit.py tabular "$E/batch.csv" --group-cols group --value-cols signal_mV --contrast group trial control
```

| 复核点 | 独立核算与示意判读 |
|---|---|
| 对照 B2:B4 | (5.1 + 5.2 + 5.3) / 3 = 5.2 mV，与 D2 一致 |
| 试验 B5:B7 | (9.1 + 9.3 + 19.2) / 3 ≈ 12.533 mV，保留一位为 12.5。D5 报 9.2，超出仅由显示精度解释的范围 |
| 留一复核 | 三次中只有暂去 B7 能重现 9.2。试验减对照的均差由约 +7.33 降到 +4.0 mV，方向不变。每组仅三条，未据此删点 |
| 证据边界 | 优先检查汇总范围是否止于 B6。若含 B7，再核对导出版本与原值是否变更。CSV 没有公式或版本史，不能认定实际漏算，更不能认定设备故障 |

若原始读数与记录一致，在方法和资源获确认后独立复核 f 与匹配对照。若对照也同向漂移，先看共同测量条件。若只有 f 稳定偏高，保留个体差异解释。真实判据、复测数和量程须由方法及精度目标决定。
