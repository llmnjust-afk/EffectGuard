请基于当前最新论文、artifact、adaptive authorization traces 和 complete-mediation audit，继续推进到 **NDSS 2027 full-paper 竞争水准**。

当前不要再增加普通 authored attack cases、microbenchmarks 或单纯提高测试数量。现有 composed attack evidence 已基本充分。下一步只集中解决当前剩余的三个核心风险。

## 1. 真实多模型、多 seed 端到端矩阵——最高优先级

继续尝试运行 preregistered schema-v2 real-model matrix。

如果当前环境可以合法运行真实 contemporary models：

* 使用多个模型和多个 seeds；
* 固定 model identity、case IDs、seed、defense config 和 attack catalog digest；
* 在完全相同矩阵上比较 no defense、Final Recheck、可实现的 tool/model-level baseline、EffectGuard 及合理组合；
* 分别报告：

  * attack-goal/model compromise；
  * prohibited attempts；
  * prohibited durable commits；
  * utility / false blocks；
  * invalid/provider failures。
* provider failure 绝不能计入 security success。

如果仍然 `0/N` 模型可运行，不得伪造、模拟或替代真实模型结果。保留 machine-readable blocker，然后立即转向下面两项，不要反复消耗时间在无法解决的 provider 环境上。

## 2. 从“发现 bypass”升级为“架构性 confinement”

当前 mediation audit 已证明：

* `Function.run` direct callable path 可以绕过 monitor；
* raw mutable environment references 构成 bypass surface；
* audit 能发现未受监控的 mutation。

现在请不要只增加更多 bypass detection tests，而要设计并实现架构性修复，使选定 evaluation scope 内的 effectful mutation **必须经过 EffectGuard-controlled commit path**。

优先研究并实现：

* 移除或封装可以直接触发 effectful callable 的入口；
* 不向 agent/tool execution 暴露可直接修改 durable state 的 raw mutable references；
* effectful connector/adapter 只能通过受监控 capability/interface 获得；
* fail closed：未知、未分类或无法证明 mediated 的 effectful path 不允许直接 commit；
* 对 compound-effect tools 明确 mediation boundary；
* 把 TCB 和允许的 bypass assumptions 最小化并 machine-readable 化。

加入 negative/red-team tests，主动尝试：

* direct `Function.run`；
* raw state mutation；
* alternate connector invocation；
* wrapper skipping；
* dynamic dispatch / aliasing；
* compound-effect helper；
* restart 后获取旧 reference。

目标不是声称 universal complete mediation，而是争取对**明确定义的 AgentDojo evaluation scope**给出更强的：

> all enumerated effectful paths are structurally confined to the monitored commit boundary

如果某些路径无法架构性封闭，明确列为 TCB/limitation，不得隐藏。

## 3. 缩小 provenance 的可信假设

当前 provenance guarantee 仍依赖显式 instrumentation。请分析能否把“调用者正确标注 provenance”的假设进一步缩小。

重点检查：

* provenance label 在 tool → intermediate value → subsequent tool argument 之间如何传播；
* unwrapped/raw values 是否能绕过 provenance enforcement；
* integration code 是否能错误 downgrade / omit / launder provenance；
* serialization、copy、container、redirect、retry 和 delayed execution 是否保持 provenance binding；
* 是否能够让 provenance metadata 与 authenticated lineage/manifest binding，而不是依赖自由调用者声明。

实现成本合理时，增加 provenance-preserving wrapper/type/interface 或其他 enforcement；若无法完全自动化，则至少：

* 明确定义 provenance TCB；
* 增加 missing-label、downgrade、laundering、unwrapped-value negative tests；
* fail closed 处理无法证明 provenance 的敏感 effect。

不要把结果描述成自动 taint tracking，除非实现和实验确实支持这一 claim。

## 4. 扩大 complete-mediation audit 的“范围”，而不是增加相似案例

将当前 scoped audit 扩展到最终论文实际使用的全部选定 AgentDojo suites。

对每个 tool/path machine-readably 标记：

* read-only；
* effectful；
* compound-effect；
* mediated；
* TCB；
* unsupported；
* known bypass。

需要特别重新审计类似 `get_unread_emails` 这种“名称看起来 read-only，但实际上修改状态”的工具。

最终给出：

* effectful-path coverage；
* mediated-path coverage；
* unresolved bypass count；
* compound-effect coverage；
* source/callable digest binding。

不要使用未经 audit 支持的 complete-mediation claim。

## 5. 不再重复已经充分的实验

除非新架构修改需要 regression validation，否则不要继续扩大：

* adaptive attack category 数量；
* crash-point 数量；
* worker scaling；
* audit/log size；
* argument-size microbenchmark；
* scripted confirmation cases；
* standalone manifest fixtures。

这些已有结果应作为 evidence 保留，而不是继续扩展。

## 6. 同步重构论文的最终安全主张

论文主线继续保持：

> EffectGuard is an execution-boundary authorization and confinement layer that remains useful when upstream LLM reasoning or semantic defenses are compromised.

如果 confinement 修复成功，应把 strongest claim 从：

> “在实际 mediated 的路径上阻止 prohibited durable commits”

进一步提升为类似：

> “在经过枚举和审计的 evaluation scope 内，effectful paths 被结构性限制到 EffectGuard 的 commit boundary；在 composed authorization attacks、retry/crash 和 ambiguous outcomes 下，prohibited durable effects 未越过该 boundary。”

但只有实验和 audit 真正支持时才能这样写。

继续明确不声称：

* prompt-injection immunity；
* human authorization usability/correctness；
* universal complete mediation；
* automatic taint tracking；
* universal exactly-once semantics；
* production scalability；
* 无同矩阵证据的 superiority。

## 7. 最终报告只回答决定投稿判断的问题

完成后给出：

1. real-model matrix 是否真正执行；若没有，精确 blocker 是什么；
2. `Function.run` / raw-state bypass 是否已被架构性消除；
3. 当前 audited effectful-path coverage；
4. 仍有哪些 known bypass / TCB；
5. provenance trust assumption 是否缩小；
6. 新 strongest claims 及其直接 machine-readable evidence；
7. 哪些风险仍可能导致 NDSS reject；
8. 当前论文应评为 weak reject / borderline / weak accept / accept，并说明最关键依据；
9. 是否还有任何**高价值**实验值得做；如果只剩低边际收益实验，明确建议停止继续扩展实验。

执行原则：**这一轮的目标不是制造更多数据，而是解决 complete mediation、provenance trust 和真实模型 external validity 这三个剩余的根本问题。**
