# 实验结果判读与异常归因 · 1.5

## 好任务

少数高读数可能改变整组判断。整批失效还会改变能回答的问题。复查实验时，应能回到每件样品、计算步骤与对照条件，知道哪些结论仍有证据、哪些还要补查。

## 好作品

安装整个目录，向 Agent 提供工单、读数、源码或报告。按 SKILL.md 实际重算，说明趋势、异常、竞争原因、复核和后续建议。把原设计与可用对象对齐，在原契约中交付结果、定位、运行状态和复跑依据。方法与证据选择见 references/methods.md 和 references/inference.md。

以下命令在本目录使用 Python 3.10+ 标准库，无需安装其他依赖。辅助工具均为本项目编写。实际训练、文档解析和渲染按现有环境记录版本与限制。

~~~sh
cat examples/task.md
python3 -B scripts/influence.py examples/signal.csv item condition signal_mV reference treated
python3 -B examples/coverage.py
~~~

influence.py 只处理两组独立对象的简单均值。design.py 负责给定设计的覆盖与唯一配对检查，接口见 references/design.md。verify.py 只核结构子集及显式附件，xlsx_raw.py 读取可信的常规 XLSX，不计算公式，详见 references/delivery.md。工单有其他规定时自行适配，保留原始状态与失败原因。

## 好效果

合成示例一，参照与处理均值为 10 和 13 mV，变化 +30%，达到 20% 门槛。若暂去 q5，处理均值为 10，变化为 0%。其他值固定时 q5 至少须为 16 mV 才达标。q5 的 19 mV 应优先核对原码和标定。没有故障证据就保留，之后用匹配条件的新试件区分设备偏差与真实异质性。

合成示例二，在筛选之前登记四个计划对象。仅 I 能计算，比值为 2。II 分母为零，III 无有效记录，IV 完全缺席。只统计有值对象会漏掉这三类问题，故保留子集并返回 can_decide=False。示例不代表平台实测增益。
