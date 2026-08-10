请重新评估并调整当前论文的研究定位，目标仍是最大化达到 **NDSS 2027 full paper** 水准，但明确接受一个约束：**本工作不做真人参与或用户研究实验**。

请不要继续把 structured confirmation 描述为 usability 或 human authorization contribution，而应重新定位论文为一篇 **execution-boundary authorization / systems-security enforcement** 工作。核心研究问题应聚焦：

> 在 tool-using agents 的上游决策、prompt、planner 或授权提议可能被攻击或出错时，能否在真实副作用的 commit boundary 上，通过 authenticated authorization、lineage、provenance、cardinality、durable reservation 和 reconciliation，阻止未授权效果，并在 crash、retry、concurrency 和 ambiguous remote outcomes 下保持明确的安全语义？

## 1. 重新定位论文贡献和 claims

检查 title、abstract、introduction、threat model、contributions、evaluation、discussion 和 conclusion。弱化任何依赖“真人正确确认”的论断，把 structured confirmation 定位为一种可信 authorization-production mechanism 的 executable realization，而不是 usability evidence。

## 2. 最大化利用现有实验

重新组织 evaluation，使现有 strongest evidence 形成清晰论证链：

- EffectPath executable specification；
- AgentDojo deterministic tool-state conformance；
- preregistered security cases；
- authenticated lineage / provenance / cardinality enforcement；
- durable reservation、crash/restart、retry 和 ambiguous commit reconciliation；
- SMTP-like 非幂等与 calendar 幂等服务语义；
- contention、recovery、audit、argument size 和 resource scaling。

不要把这些描述成“真实 LLM 攻击结果”，而要说明它们分别验证哪一个系统安全性质。

## 3. 识别在“不做人类实验”前提下仍必须补充的实验，并按 NDSS 价值排序

优先考虑：

- 真实多模型、多 seed AgentDojo prompt-injection evaluation；
- 在统一 case/model/seed 矩阵上的 no-defense、Final Recheck、tool filtering、model-level defense、EffectGuard 及组合比较；
- EffectGuard 各机制的 ablation study；
- adaptive/cross-tool/retry/delay/provenance-laundering 等攻击的端到端 prohibited-commit evaluation；
- 更多真实服务状态与故障组合；
- authorization manifest 错误、过宽授权、过期授权和被篡改授权情况下的 robustness；
- performance/security trade-off 和 false-block/utility 分析。

对每项说明它解决哪个潜在审稿质疑，以及是否真正值得实现。

## 4. 如果真实 LLM 当前不可运行，不要伪造结果

保留 blocker，但把所有与模型无关、能够显著增强 systems-security claim 的实验先完成。明确区分：

- model compromise / attack-goal achievement；
- authorization violation；
- prohibited effect attempted；
- prohibited effect committed；
- false block；
- invalid/provider failure。

## 5. 寻找最适合当前证据的论文叙事

不要强行把论文包装成人机交互或 prompt-injection detection 工作。优先考虑“即使上游语义防御失败，execution boundary 仍提供独立安全层”的 defense-in-depth 叙事，并与 capability systems、reference monitors、transaction/recovery、agent security 和 prompt-injection defenses 建立清晰联系。

## 6. 最后给出一个具体 gap analysis

- 当前最强的 3–5 个贡献；
- 当前最可能导致 NDSS reject 的 3–5 个问题；
- 不做人类实验后哪些 claims 必须删除或收窄；
- 最值得新增的实验，按“录用概率提升 / 实现成本”排序；
- 哪些实验已经足够，不应继续投入；
- 如果完成建议实验，论文最合理的最终定位和主 claim 是什么。

执行时保持严格 claim discipline。不要为了“像 NDSS”而扩大未经实验支持的结论，也不要把 scripted confirmation 描述成真人授权证据。目标是**围绕现有最强的 systems-security evidence 重构论文，并把有限实验预算投入到最能提高外部有效性和安全说服力的地方。**
