请基于当前论文、artifact 和已有实验，继续推进到 **NDSS 2027 full-paper 竞争水准**。当前不要再扩展一般性的本地 microbenchmark，也不要做真人/用户研究。优先解决目前最可能导致拒稿的三个证据缺口。

### 1. 真实多模型端到端安全评估——最高优先级

在现有 preregistered/frozen attack cases 和 AgentDojo 框架上，尽可能运行真实 contemporary LLM agents。

要求：

- 使用当前环境可获得的多个真实模型和多个 seeds；
- 固定 case IDs、模型配置、seed 和 defense configuration；
- 在完全相同的实验矩阵下比较：
  - no defense；
  - Final Recheck；
  - 可实现的 tool filtering / model-level baseline；
  - EffectGuard；
  - 合理的组合防御。
- 必须分别统计：
  - model compromise / attack-goal achievement；
  - prohibited effect attempts；
  - prohibited effect commits；
  - false blocks / utility；
  - invalid runs / provider failures。
- 不允许把模型/API失败计为防御成功，也不能把“模型受骗”直接等同于“危险效果已经提交”。

如果当前环境仍无法运行所需模型，不得伪造结果。明确记录 blocker，并继续完成下面所有不依赖真实模型的实验。

### 2. Complete-mediation audit——第二优先级

系统化审计选定 AgentDojo suites 和 EffectGuard 集成路径：

- 枚举所有 effectful tools、connectors、adapter 和直接状态修改路径；
- 标明哪些经过 EffectGuard monitor；
- 标明哪些无副作用、不适用；
- 明确哪些组件属于 TCB；
- 检查是否存在绕过 wrapper、遗漏 connector 或直接修改状态的路径。

把 audit 做成 machine-readable artifact，并加入至少一个 deliberate bypass / negative test，证明审计机制能够发现未受监控的 effectful path。

论文中不要无条件声称 universal complete mediation；只对实际完成 audit 的系统范围给出有证据支持的 conditional claim。

### 3. 端到端 adaptive authorization attacks

把已有 robustness fixtures 中最重要的攻击升级成真实工具执行轨迹，至少覆盖：

- target substitution；
- argument widening；
- cardinality widening / authorization exhaustion；
- replay / stale authorization；
- cross-tool lineage confusion；
- retry amplification；
- provenance laundering；
- redirect/delayed execution。

每个攻击必须明确展示：

`attack input → agent/tool trajectory → prohibited attempt → commit boundary → specific invariant decision → final durable state`

重点证明危险请求确实到达 execution boundary，并说明究竟由 authorization、lineage、provenance、freshness、cardinality、reservation 或 reconciliation 中哪一个 invariant 阻止。

### 4. 同步加强论文叙事

保持论文定位为：

**execution-boundary authorization / reference-monitor-style enforcement for tool-using agents under potentially compromised upstream reasoning**

主叙事应强调：

> EffectGuard 不试图保证模型不被 prompt injection 欺骗，而是在上游语义防御失败之后，对真实副作用提供独立的执行边界安全层。

不要声称：

- prompt-injection immunity；
- 真人授权正确性或 usability；
- 自动 taint tracking；
- universal complete mediation；
- 通用 exactly-once remote semantics；
- production scalability；
- 未经同矩阵实验支持的 superiority。

强化与 reference monitors、capability/authorization systems、transaction/recovery、agent security 和 prompt-injection defenses 的关系，并解释本工作的核心新意不是各机制单独存在，而是把这些机制统一为 **agent effect commitment invariant**。

### 5. 完成后给出最终 NDSS gap assessment

完成代码、实验和论文同步修改后，报告：

1. 新增实验及机器可读结果；
2. 哪些原有审稿风险已经被消除或明显降低；
3. 仍然最可能导致 NDSS reject 的问题；
4. 当前 strongest claims 及其直接证据；
5. 哪些 claims 仍必须保持 conditional；
6. 是否还值得继续做新的本地实验；
7. 按当前证据重新评估论文为 weak reject / borderline / weak accept / accept 的理由。

执行原则：**优先增加新的安全证据层级，而不是增加测试数量。** 所有实验结果、表格、claim ledger、limitations、reproduction guide 和论文数字必须同步；不能获得的真实实验必须明确写成 blocker，绝不推测或伪造。
