# 最小调用示例（Minimal Illustrative Example）

> **重要声明**：本目录为完全合成的最小教学示例，仅用于演示本 Skill 的输入格式、CLI 调用流程与输出结构，**绝不代表正式评测案例或正式答案**。

## 1. 示例输入文件

- `sample_case.json`：模拟运行时 `/input/case.json`，包含 `case_id`（`example-synth-assay-01`）和 `output_contract`。
- `sample_assay.csv`：模拟双批次（`Batch_A`、`Batch_B`）合成测定读数，刻意包含：
  - 其余数值（约 `10.0`–`10.5 mg/L`）；
  - 1 个跨口径强异常点（`S05`，第 6 行 `28.4`）；
  - 1 个超量程标记（`S08`，第 9 行 `>ULOQ`）；
  - 1 个缺失值（`S09`，第 10 行空白）。

## 2. 调用命令（先进入 skill/examples/minimal_example 再执行）

```bash
# 1) 盘点输入与契约
OUT=$(mktemp -d)
cp sample_case.json "$OUT/case.json"
python3 ../../scripts/exp_audit.py scan . "$OUT/case.json"

# 2) 剖析合成测定表（指定批次和处理分组、缺失、超量程与多阈值异常）
python3 ../../scripts/exp_audit.py tabular sample_assay.csv --group-cols batch,group --value-cols concentration_mg_L

# 3) 验证示意输出是否满足 sample_case.json 契约（只读审计）
cp sample_result_example.json "$OUT/result.json"
python3 ../../scripts/exp_audit.py check "$OUT" --case-json sample_case.json --strict
```

## 3. 预期行为说明

- `tabular` 会在 `sample_assay.csv` 中精确检出第 6 行 `E6`（`S05=28.4`）为 `high_consensus` 异常（`Modified-Z` 与 `Tukey IQR` 均超阈），同时在 `edge_case_flags` 中显式报告 1 个 `saturated_or_over_range`（`>ULOQ`）且不强行将其转换为数字。
- `check` 会对照 `sample_case.json` 的 `output_contract` 校验 `sample_result_example.json`，返回 `"overall_status": "PASS"`。
