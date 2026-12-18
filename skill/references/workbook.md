# 原始工作簿、论文和跨源核对

## 全量清点，逐块落到单元格

```bash
python3 "$A" tabular "$BOOK" --out "$W/book.json" --brief
python3 "$A" pdf "$PAPER" --dump-text "$W/paper.txt" --out "$W/pdf.json" --brief
```

用 `io_utils.read_xlsx_workbook` 查看原行与全部公式。示意脚本接收实际工作簿路径，保存每个非空单元格坐标。大表只打印块边界和争议区域。

```python
import sys
from io_utils import read_xlsx_workbook, index_to_col_letters
for sh in read_xlsx_workbook(sys.argv[1])["sheets"]:
    print(sh["name"],sh["n_rows"],sh["n_cols"],sh["merged_cells"],sh["formula_count"])
    for i,row in enumerate(sh["rows_raw"],1):
        print(" | ".join(f"{index_to_col_letters(j)}{i}={v}" for j,v in enumerate(row) if v.strip()))
```

建立工作表清单，逐页记名称、真实范围、区块、作用、样本/批次、横纵轴及单位、空白/标准/对照、独立与技术重复、公式与来源、是否纳入及理由。核对题面期望数量、隐藏页和重复页。通用工具每页猜一个主表头，不适合横向多区块、转置矩阵、跨行表头或汇总混排。遇到这些情况按原坐标定义区间并重整成长表，保留源行列映射。检查首末值和合并标题的适用范围。空白、装饰行、小计、均值±SD、公式复用和重复粘贴均不得增大 n。

## 复算主结果

1. 全文定位研究问题、样本身份、单位定义、方法、判据、表图、脚注与局限性。在文本检索同义词、实际列名、报告值及相邻行，命中列表有上限。用 `pdf --pages 2-4` 查看所需页，低文本页可加 `--ocr`。多栏或图表、上下标、小数点、μ 与 m、% 和 ± 必须渲染原页核对，例如 `pdftoppm -f "$P" -l "$P" -singlefile -png -r 160 "$PAPER" "$W/page"`。记 PDF 页序、印刷页、表/图号和段落。OCR 不清则保留不确定性。
2. 明确论文和表格的样品、方法、条件、时间、单位和统计层次是否相同。对 Cefixime 等案例从材料判定实际检测量和设计。不要根据名称假定是溶出、临床、药代或某种方法验证。配方/编号、处理、响应、对照按原表定义。
3. 从主张反查表图值 → 汇总页 → 中间公式 → 原始读数。核查 `formulas`、`uncached_formulas`、绝对/相对引用、跨页引用、隐藏行、重复区间、错误标记和缓存。共享公式占位需找母公式。缓存值仅是文件记录。用原始单元格独立重算，禁止执行任意公式文本。未解析的外部引用写为缺失。百分比单元格核对显示格式与存储比例。
4. 按实际方法选择复算。若有校准，核对 x/y 方向、空白扣除、截距、权重、有效范围、残差和回算偏差，再核对稀释、体积、取样与单位链。高相关不足以验证范围外预测。若有回收率或百分比，逐项写出分子、分母、是否扣本底与基准量。若有时间曲线，核对同一对象、累计量与瞬时量、采样补偿是否有依据。若有重复，分别复算组内均值、SD、RSD 与汇总口径。接近零时不解读相对差或 RSD。禁止补造原始重复。
5. 对每个主指标和临界对象写对账行。保留原始数、独立复算数、工作簿缓存/报告数、论文数、可比单位、绝对差和相对差分母。先核实四舍五入精度、截尾、不同分母、不同筛选范围和换算，再判定冲突。若只知展示精度，可用末位半单位检查四舍五入相容性并说明假设。10 倍比值只提示查换算，不能直接改数。
6. 在已对齐的一行一键表上运行 `python3 "$A" reconcile "$LEFT" "$RIGHT" --left-id-col "$ID1" --right-id-col "$ID2" --left-val-col "$V1" --right-val-col "$V2" --out "$W/diff.json"`。多重键先合成无冲突 ID，日期/批次/剂量/方法相同才可比。工作簿需指定相应 sheet，检查行号。显式指定有依据的 `--rel-tol`、`--abs-tol`，工具默认 2% 或 1e-6 仅作筛查，相对差分母取两绝对值较大者。
7. 最终按“可复现、仅舍入相容、方法依赖、矛盾、无法核实”逐项归类。冲突两种口径都保留，给出会改变与不会改变的结论。仅当材料提供适用阈值、方向、边界等号及聚合层级时才判断合规。若有争议，展示两种解释及需谁确认的原始记录。没有原始数据支撑的论文结论仅作引述。

## 跨区块复算

```bash
python3 "$A" ranges "$BOOK" --out "$W/areas.json"
python3 "$A" ranges "$BOOK" --plan "$W/plan.json" --out "$W/checks.json"
```

首条给每页尺寸、连续非空行及其非空列区块、少量带坐标的原值和缺缓存位置。连续标题可能连起独立区块，须核对实际布局。第二条读取自己按原件写的 JSON 数组。下列仅演示输入格式，全部值和位置替换成实际材料。表内、论文两个对照可用相同原区间及不同 id。

```json
[
  {"id":"mean-table","sheet":"Raw","range":"C4:C9","stat":"mean","unit":"mg/L","reported":{"sheet":"Summary","cell":"B7","unit":"mg/L","decimals":2}},
  {"id":"sd-paper","sheet":"Raw","range":"C4:C9","stat":"sd_sample","unit":"mg/L","reported":{"source":"example.pdf p.3 Table 2 row X","value":1.23,"unit":"mg/L","decimals":2}}
]
```

- stat 支持 mean、median、sum、min、max、sd_sample、sd_population 和 rsd_pct（样本标准差除以均值绝对值再乘 100，近零均值不解释）。CSV/TSV 的 sheet 取文件名去掉最后一个扩展名。每项只选同一指标的原始数字矩形，不能混入小计、单位行或派生公式。reported 可省略。计划中的值、单位和展示位数由 Agent 回看原件确认。Excel 比例存储值与展示百分数先统一，不盲比。
- delta 为复算减报告值。无展示位数仅列差值。有位数只检查是否位于半个末位单位内，边界需核查舍入方式。复算相容不能证明原公式正确。输入含缺测、删失、文本或公式，输出 unresolved 和阻塞格，按原方法单独处理。统计口径、单位、阈值不清时并列可能口径和决策影响，不能直接判定质量合格。对非连续、加权、校准逆算等关系在 W 自行重算，记录中间量和每个来源。

均值与有明确展示位数的报告冲突时，查看 `single_omission_candidates`。这是一项逐一暂去单格的诊断。列出所有能落回舍入范围的候选及总尝试数。即使只有一个吻合，也需用原公式范围、筛选状态、历史版本或日志判断是否实际漏算。保留全量结果。见 [可复跑示例](../examples/mean_check/README.md)。
