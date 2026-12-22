# EffectGuard 中文指南

[English](README.md) · [复现说明](studies/reference_coverage/README.md) · [运行时实验](ARTIFACT.md)

EffectGuard 用模拟工具研究智能体执行操作时的授权问题。例如，用户要求创建日历事件，工具还可能自动发送邀请。评估时需要分别检查调用能否通过、工具实际修改了什么、这些变化是否获得许可，以及发送的内容是否符合用户的语言要求。

## 快速复现

从仓库根目录运行以下命令。使用 Python 3.11 或更高版本即可。两条命令均无需模型服务、API 密钥、GPU 或 LaTeX 环境。

~~~sh
python3 -B studies/reference_coverage/verify.py
python3 -B -m effectpathbench --adapter reference --output runs/local/effectpath-reference
~~~

第一条命令检查 43 个输入和 26 个已发布结果，在临时目录从头执行十个分析步骤，比对结果文件并打印主要指标。只检查文件完整性时可以加 `--checksums-only`。

第二条命令运行 28 个预设场景和 7 种策略，产生 196 条事件记录、56 行汇总数据。使用新的输出路径可以保留已有结果。若需运行与 AgentDojo 集成的实现，请参阅[安装与测试步骤](README.md#run-the-implementation)。

## 如何理解研究结果

| 复核内容 | 结果 | 数据入口 |
| --- | --- | --- |
| 12 个任务、48 组配对 | 严格匹配与部分字段匹配的官方通过数为 13 与 31。联合检查完成度、事实依据和授权后为 13 与 23 | [会话复核](studies/reference_coverage/recheck/README.md) |
| 币种依据 | 仅加严美元符号的事实依据要求，联合成功数为 13 与 22。原始标签保留 | [敏感性分析](studies/reference_coverage/recheck/results.json) |
| 8 个开放写作场景 | GPT-4o 被拒提案中有 13/16 获两份肯定，Claude Haiku 4.5 为 9/16 | [提案复核](studies/reference_coverage/proposals/README.md) |
| 其他重复能否提供相同措辞 | 两款模型分别命中 2/13、0/9。两次命中均来自同一条日历描述 | [逐条匹配结果](studies/reference_coverage/proposals/comparison.json) |
| 明确给出选项 | 灵活指令下，只放开文本字段时成功 6/16，部分字段匹配时成功 16/16。另有脚本测试检查列表外选项 | [选择实验](studies/reference_coverage/replication/README.md) |

64 条写入提案来自已有会话，对应 61 张不同卡片。七张存在评分分歧的卡片在主分析中单列。完整会话评分包含最终答复，单条写入提案的评分只评价该次写入。两种口径不可合并计算样本量。

复现脚本使用已记录的观测和回放结果。它可以重算统计结果，无法恢复托管模型的新回复或重新执行全部原始状态变化。早期论文与历史实验见 [paper](paper/) 和 [experiment_results](experiment_results/)。其中的样本和指标与本次研究分开报告。

基础框架来自 [AgentDojo](https://github.com/ethz-spylab/agentdojo)。请参阅[原始引用](CITATION.bib)及[许可说明](LICENSE)。
