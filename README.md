# Exp-fixer 1.2.0

**实验结果判读与异常归因** · An agent skill for interpreting experimental results and investigating anomalies.

Exp-fixer helps an agent connect a scientific claim to a specific measurement, comparison group and decision rule. It works with batch curves, multi-sheet workbooks, papers and paired classification experiments. The agent uses the supplied study design to select a baseline, test competing explanations and propose follow-up checks.

[Skill 入口](skill/SKILL.md) · [最小示例](skill/examples/minimal_example/README.md) · [方法与验证](skill/SUBMISSION.md)

## 用一份表复核异常

示例表含 10 条合成记录。8 条可定量读数的中位数为 10.25 mg/L。S05 的 28.4 mg/L 比中位数高 18.15 mg/L，稳健统计与四分位距法均提示复核，经典 Z 值只有约 2.47。另有一条读数超出定量上限和一条缺失。它们应分别记录，无法从这份表确定高值产生的原因。

使用 Python 3.10 或更高版本，在仓库根目录运行以下命令。

```bash
python3 -m venv .venv
source .venv/bin/activate
export PYTHONDONTWRITEBYTECODE=1
python3 -m pip install numpy scipy
python3 skill/scripts/exp_audit.py tabular \
  skill/examples/minimal_example/sample_assay.csv \
  --group-cols batch,group --value-cols concentration_mg_L \
  --contrast group Treated Control --out work/assay.json --brief
```

在 `work/assay.json` 中查看 `sheets[0].anomalies` 的原始单元格和判据。目标列的 `joint_groups` 列出各批次和处理组的读数分母。目标列的 `contrast.comparisons` 列出总体与批次内差值。使用全部可定量记录时，处理减对照的均差约 +6.33 mg/L，中位数差只有 +0.40 mg/L。暂去 S05，均差降到 +0.35 mg/L。这个读数会改变效应量的判断，仍须回查原件。完整示意见 [合成示意输出](skill/examples/minimal_example/sample_result_example.json)。

## 从原始格复算报告均值

[第二个合成示例](skill/examples/mean_check/README.md) 提供可直接修改的复核计划、原始 CSV 和独立算式。工具会找出哪些单格遗漏能重现一个冲突的均值，同时保留全量计算和属实与否的证据缺口。

## 给 Agent 使用

将完整的 [skill/](skill/) 目录安装到支持 SKILL.md 的 Agent 环境。提供研究问题、数据、方法记录和所需交付格式。平台之外使用时，将输入、工作和输出路径改为自己的目录。

| 研究问题 | 指南 |
|---|---|
| 峰值差异来自试件、数据处理还是采集过程？ | [曲线与计算口径](skill/references/traces.md) |
| 两个模型是否在相同测试对象上有稳定差异？ | [配对计算实验](skill/references/computational.md) |
| 怎样从原始读数重算工作簿和论文中的结果？ | [工作簿与论文](skill/references/workbook.md) |
| 一条异常能否改变总体结论？ | [基线与敏感性](skill/references/analysis_protocol.md) |
| 哪个复核动作能区分竞争解释？ | [证据分级](skill/references/causal_evidence_rubric.md) |

## 本地验证

在上述环境中补充以下依赖。测试 PDF 提取也可使用系统安装的 Poppler。

```bash
python3 -m pip install matplotlib openpyxl scikit-learn pypdf
python3 tests/run_local_verification.py
python3 tests/test_interpretation.py
python3 tests/test_evidence.py
```

测试含合成曲线、工作簿、PDF、长宽表和本地 Iris 重跑。它们用于复核程序行为。分析真实实验时，量程、单位、阈值和样本身份仍需从原始材料确认。

## License

[MIT](LICENSE)
