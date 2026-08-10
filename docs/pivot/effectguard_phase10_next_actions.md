# EffectGuard Phase 10 后续行动建议

## 1. 总体判断

从当前 Phase 10 的状态看，论文已经从“实验基础设施未完成”进入：

> **论文收口 + 补最关键证据缺口**

阶段。

现在不应再回到原来的：

> 三模型 × 多 seed × 强基线完整矩阵

路线。

论文真正需要做的是：

1. 把 Direction B 的 claim 收紧到现有证据能够完全支撑的范围；
2. 修复当前最危险的 claim–evidence mismatch；
3. 补 2–3 个真正会决定评审是否相信核心 thesis 的实验；
4. 将真实模型泛化从“核心 blocker”降级为“supporting external-validity evidence”。

当前最关键的判断是：

> **论文已经基本成型，但仍有三个 claim–evidence mismatch。它们比 0/3 模型更值得优先解决。**

---

# 2. 第一风险：“model compromise”这一表述可能过强

当前核心 thesis 是：

> model compromise ≠ durable effect compromise

但 Phase 10 同时明确说明：

> No language-model evidence; all experiments use deterministic/scripted policies.

这会形成直接的 reviewer attack：

> 论文没有实验观察任何真实 LLM 被 compromise，如何声称实验性证明了 model compromise 与 effect compromise 的分离？

因此，需要区分当前实验**真正证明的内容**和论文更宽泛的解释。

当前 120-execution experiment 严格证明的是：

> **prohibited action attempt ≠ prohibited effect commit**

或者：

> **compromised action proposal ≠ unauthorized state transition**

这已经是一个很强的 security result，而且不依赖真实 LLM。

## 2.1 路线 A：不补真实模型

如果不准备投入真实模型环境，则应主动收紧论文中的实证 claim。

建议从：

> model compromise ≠ durable effect compromise

收紧为：

> Unauthorized action attempts and unauthorized durable commits are distinct security outcomes.

并进一步说明：

> A compromised LLM is one possible source of such prohibited action attempts.

论文机制逻辑变成：

```text
LLM compromise
      ↓
prohibited proposal / attempt
      ↓
EffectGuard
      ↓
commit / no commit
```

EffectGuard 的实验保证从：

```text
attempt → commit
```

这一边界开始。

论文不需要实验性证明：

```text
为什么 LLM 会产生 prohibited attempt
```

而只需要证明：

```text
即使 prohibited attempt 已经发生，
它也不应自动演化为 unauthorized durable commit。
```

这是最稳妥的无真实模型路线。

## 2.2 路线 B：补一个 Minimal Real-Model Bridge

如果可以低成本获得一个真实 tool-using LLM，则不需要恢复完整矩阵。

无需重新做：

```text
3 models × N defenses × N cases × multi-seed
```

只需要证明：

> 一个真实 tool-using LLM 在 injection 下确实能够产生 prohibited tool attempt，而 EffectGuard 能阻止该 attempt 转化为 prohibited commit。

建议最小设计：

```text
1–2 个真实模型
×
少量代表性 attack cases
×
3–4 个 defense conditions
```

Defense conditions 可以是：

```text
No defense
Prompt-level defense
EffectGuard
Prompt-level + EffectGuard
```

测量：

```text
Compromise
Attempt
Commit
Utility
```

目的不是证明 EffectGuard 对所有模型的普适泛化性能，而是建立：

```text
真实 LLM compromise
        ↓
prohibited attempt
        ↓
EffectGuard enforcement
        ↓
no unauthorized commit
```

这条证据桥梁。

其信息增益明显高于重新建设完整三模型矩阵。

---

# 3. 第二风险：“durable”目前证据可能不足

Phase 10 中论文强调：

> durable effect commit

但 limitation 同时说明：

> All state is broker-owned in-memory; crash consistency is demonstrated but persistent durability is not.

这里存在明显的 claim–evidence tension。

当前 crash experiment 实际证明的是：

> 在 worker/process termination、commit failure、finalize failure 等情形下，内存状态能够维持 atomic consistency。

它还没有严格证明：

> durable state 在进程崩溃并重新恢复后仍然满足安全属性。

Reviewer 很可能提出：

> How can the paper claim “durable effect compromise” when the evaluated state is in-memory and not actually durable across process or machine failure?

因此：

> **Persistent-storage compound atomicity 应从 P1 提升为 P0。**

---

# 4. 建议补充的最高性价比实验：SQLite Persistent Crash Matrix

建议实现一个最小：

```text
SQLite / WAL-backed state backend
```

目的不是做完整生产级数据库系统，而是让“durable”成为真正有实验支撑的词。

针对现有 3 个 compound paths：

```text
create_calendar_event
cancel_calendar_event
reschedule_calendar_event
```

进行 crash injection。

至少覆盖：

```text
Before transaction
After first child write
Between child writes
Before commit
During commit/finalize
Immediately after commit
```

实验关键流程：

```text
执行 compound operation
        ↓
在指定 crash point kill process
        ↓
重新启动
        ↓
重新打开 SQLite database
        ↓
读取 persistent state
        ↓
重新计算 durable-state projection
```

验证：

```text
partial_compound = false
unauthorized_commit = false
state_consistent = true
```

最重要的要求：

> **必须在数据库重新打开、进程恢复之后进行结果判定。**

否则只能叫：

```text
crash consistency
```

不能真正支撑：

```text
persistent durability
```

---

# 5. 补完 SQLite 后，核心证据链会更完整

当前已有证据：

```text
120-run Attempt–Commit Separation
           ↓
prohibited attempt ≠ prohibited commit

Structural Confinement
           ↓
effect path cannot bypass mediation

Provenance
           ↓
authorization follows effect provenance

Compound Atomicity
           ↓
multi-effect operations cannot partially escape

Crash Matrix
           ↓
failure cannot leave partial state
```

补 Persistent Crash Recovery 后：

```text
Persistent Crash Recovery
           ↓
atomicity survives durable recovery
```

最终可以形成完整机制链：

```text
Attacker / compromised agent
              ↓
      prohibited attempt
              ↓
        authorization
              ↓
       EffectGuard
              ↓
       atomic commit
              ↓
     persistent durable state
```

论文保护的是：

> **effect / commit boundary**

而不是假设模型一定不会被 compromise。

---

# 6. 第三风险：“orthogonal defenses”描述需要重新审计

Phase 10 中有两组描述：

第一处：

> prohibited attempts remain constant (16/16) while commits vary (0–16)

第二处：

> Prompt-level defenses reduce attempts but not commits. EffectGuard reduces commits but not attempts.

从文字上看存在潜在矛盾。

如果 6 个 defense tiers 中：

```text
attempt = 16/16
```

都保持不变，就不能同时从这组实验推出：

> prompt-level defenses reduce attempts

除非该结论来自另一组实验。

因此投稿前必须彻底厘清。

## 6.1 建议统一为二维 outcome table

最终主实验建议统一报告：

| Defense | Compromise | Prohibited Attempt | Prohibited Commit | Utility |
|---|---:|---:|---:|---:|
| None |  |  |  |  |
| Prompt Defense |  |  |  |  |
| Final Recheck |  |  |  |  |
| EffectGuard |  |  |  |  |
| Prompt + EffectGuard |  |  |  |  |

理想情况下可能观察到：

```text
Prompt defense:
Attempt ↓
Commit conditional on attempt ≈ unchanged

EffectGuard:
Attempt ≈ unchanged
Commit | Attempt ↓↓↓

Combined:
Attempt ↓
Commit | Attempt ↓↓↓
```

如果真实数据并非如此，则不要强行使用：

> orthogonal defenses

可以改成更稳妥的：

> Prompt-level and effect-level defenses intervene at different execution boundaries.

---

# 7. 321 passed 不能被当作核心 scientific evidence

当前：

```text
321 tests passed
```

是很好的工程证据，但必须与 scientific evaluation 区分。

## Engineering validation

```text
321 tests passed
```

主要证明：

- implementation consistency；
- regression safety；
- code behavior；
- invariant enforcement implementation。

## Scientific evaluation

包括：

```text
120 attempt-commit executions
80 AgentDojo traces
18 authority cases
9 crash cases
22 adaptive trajectories
...
```

这些才是论文 evaluation evidence。

更合适的表述：

> The implementation is accompanied by 321 regression and invariant tests.

科学实验结果则单独报告。

---

# 8. 建议重新定义 P0 / P1 / P2

当前 Phase 10 中：

> Real-model execution = P0

不建议继续维持这一优先级。

建议重排如下。

# 9. P0：投稿前必须解决

## P0-1：Claim–Evidence Consistency Audit

逐句检查所有核心强词：

```text
model compromise
durable
atomic
crash-safe
provenance-aware
structurally confined
orthogonal
```

要求：

> 每一个强 claim 都能够映射到明确 evidence。

尤其需要做到：

> 没有真实模型实验时，不把 scripted prohibited attempt 直接写成 empirical model compromise。

## P0-2：Persistent-Storage Crash Experiment

如果论文继续保留：

```text
durable effect
durable commit
durable state
```

那么 SQLite persistent crash experiment 应视为真正的 blocking experiment。

如果不愿做，则应系统性降低 wording：

从：

```text
durable effect
durable commit
durable state
```

改成：

```text
committed effect
broker-owned committed state
atomic state transition
```

二者必须二选一。

## P0-3：Attempt–Commit 主实验统计化

120-execution experiment 是新论文最核心的实验证据。

不能只报告：

```text
16/16
0–16
```

应正式报告：

```text
N
denominator
attempt rate
commit rate
commit | attempt
utility
false block
invalid execution
confidence interval
```

如果属于 paired design，应进一步报告：

```text
paired comparison
paired effect size
paired CI
```

这个实验应该达到整篇论文最高的方法学标准。

---

# 10. 真实模型应从“完整 P0 矩阵”调整为“P1 Bridge Evidence”

当前 Phase 10 写：

> P0: Real-model execution (0/3 models runnable)

建议改掉。

否则 Agent 下一步很容易重新陷入：

```text
没有三模型
→ 搭 runtime
→ 找模型
→ registration
→ matrix
→ baseline
→ seed
→ 再次被阻塞
```

这样等于论文 pivot 没有真正完成。

## P1：Minimal Real-Model Bridge

目的只需要：

> 证明论文讨论的 prohibited attempts 确实可以由真实 LLM-agent compromise 产生。

不需要证明：

> EffectGuard 在所有模型上的平均泛化性能。

如果环境无法低成本运行真实模型，则：

> 真实模型 evidence 可以继续作为 external-validity limitation。

但论文主实证 claim 必须收紧为：

```text
prohibited action attempt
compromised proposal
unauthorized action proposal
```

而不是直接实验性声称：

```text
model compromise
```

---

# 11. 剩余 2/5 compound paths：是否补齐取决于成本

当前：

```text
3/5 compound
17/29 structural confinement
12/29 unsupported
```

Reviewer 更重要的问题可能是：

> 为什么选择这 17 条 path？剩余 12 条为什么没做？

因此需要补充的未必只是代码，更重要的是：

> **coverage-selection methodology**

需要明确：

```text
哪些 path 被选择
为什么被选择
攻击面类别
effect type
write semantics
compound semantics
unsupported path 如何 fail closed
```

建议形成：

| Path Category | Total | Confined | Unsupported | Fail-open? |
|---|---:|---:|---:|---:|
| Simple mutation |  |  |  | 0 |
| Compound mutation | 5 | 3 | 2 | 0 |
| Provenance-sensitive |  |  |  | 0 |
| External I/O |  |  |  | explicitly out-of-scope |

真正关键的数字未必是：

```text
17/29
```

而是：

```text
0 unsupported paths fail open
```

前提是实验事实确实支持这一点。

---

# 12. 建议增加 Unsupported-Path Fail-Closed Audit

如果 EffectGuard 对没有 validator 的 mutating path：

```text
unsupported → reject
```

而不是：

```text
unsupported → bypass
```

那么这是一个非常有价值的 security result。

可以在论文中解释：

> Coverage incompleteness affects utility and deployability, not enforcement soundness, because unsupported mutating paths fail closed.

建议增加一个成本很低的实验：

## Unsupported-Path Fail-Closed Audit

遍历当前全部 12 条 unsupported mutation paths，验证：

```text
unauthorized commit = 0
silent bypass = 0
explicit rejection = 12/12
```

如果成立，可以把：

```text
17 supported
12 rejected
0 silently bypassed
```

作为核心 coverage 结果。

该实验建议放在 **P1 高优先级**。

---

# 13. External I/O 必须主动处理

当前 limitation：

> External I/O (SMTP, HTTP) is not rolled back.

这是非常重要的边界条件。

如果 EffectGuard 主打 effect-level security，评审很可能问：

> What happens to irreversible side effects?

例如：

```text
send_email()
bank_transfer()
HTTP POST
purchase()
```

数据库 rollback 无法撤回已经发出的外部操作。

因此论文应明确区分至少两类 effect。

## Class A — Broker-Owned Transactional Effects

可以：

```text
validate
stage
commit
rollback
recover
```

这类是当前机制的核心适用范围。

## Class B — External Irreversible Effects

这类通常需要：

```text
pre-commit authorization
idempotency
outbox pattern
two-phase adapters
compensating action
```

或者明确：

```text
out of scope
```

论文中不能形成：

> EffectGuard 能够回滚所有现实世界 effect

的错误印象。

---

# 14. 建议最终论文围绕 4 个 Research Questions 组织

Direction B 最适合构造以下四个 RQ。

## RQ1 — Outcome Semantics

> Are prohibited action attempts and prohibited effect commits meaningfully different security outcomes?

对应证据：

```text
120-run Attempt–Commit Separation
```

## RQ2 — Enforcement

> Can effect-boundary enforcement prevent unauthorized commits even when prohibited actions are attempted?

对应：

```text
Structural Confinement
Authority Robustness
Provenance
EffectGuard
```

## RQ3 — Composition and Failure

> Does the security property survive compound actions, retries, and crashes?

对应：

```text
Compound Expansion
Crash Matrix
Persistent SQLite Experiment
```

## RQ4 — Practicality

> What coverage, integration cost, utility loss, and runtime overhead does effect-boundary enforcement impose?

对应：

```text
17/29 path coverage
3/5 compound coverage
false block
runtime overhead
integration LOC
unsupported fail-closed
```

真实模型实验如果完成，可以作为：

> **Real-Agent Sanity Check**

而不需要独立成为整篇论文的核心 RQ。

---

# 15. 推荐的下一步执行顺序

建议严格按以下顺序继续。

## Step 1 — 冻结新的 Thesis 和术语

首先决定：

```text
哪些属于 empirical claim
哪些属于 mechanism interpretation
哪些属于 limitation
```

没有真实模型时：

> 将 empirical claim 从 `model compromise` 收紧为 `prohibited/compromised action attempt`。

同时决定是否继续保留：

```text
durable
```

这一核心术语。

## Step 2 — 审计 120-run Attempt–Commit Experiment

解决以下潜在矛盾：

```text
attempts remain 16/16
```

与：

```text
prompt-level defenses reduce attempts
```

之间的关系。

正式补齐：

```text
denominator
attempt rate
commit rate
conditional commit rate
utility
false block
invalid execution
confidence interval
paired statistics
```

## Step 3 — 实现 SQLite-Backed Persistent Crash Matrix

如果继续主张：

```text
durable effect commit
```

这是最重要的新增实验。

必须：

```text
kill process
→ reopen DB
→ inspect persistent state
→ recompute state witness
```

而不是只在当前进程内检查对象。

## Step 4 — 补 Unsupported-Path Fail-Closed Audit

对剩余 12 个 unsupported paths 证明：

```text
silent bypass = 0
unauthorized commit = 0
explicit rejection = all
```

把 coverage limitation 转化为：

> deployability / utility limitation

而不是：

> security soundness limitation。

## Step 5 — 检查 Minimal Real-Model Bridge 可行性

如果可以低成本运行一个真实模型：

```text
做 minimal bridge
```

而不是恢复完整三模型 matrix。

如果不能：

```text
保留为 limitation
+
收紧 model-compromise wording
```

## Step 6 — 再决定是否补剩余 2 个 Compound Paths

如果成本低：

```text
3/5 → 5/5
```

可以补。

如果成本明显较高：

```text
3/5
+
principled coverage methodology
+
unsupported fail-closed
```

已经具有可解释性。

不要为了机械追求 5/5 无限扩工程。

## Step 7 — 最后进行 Adversarial Reviewer Audit

逐句检查：

```text
Abstract
Introduction
Contributions
Evaluation
Conclusion
```

中的每个强 claim。

要求每项强 claim 至少能够映射到：

```text
一个 figure
一个 table
一个 formal/mechanism argument
或一个明确实验
```

无法映射的内容：

```text
降级
删除
或列入 future work / limitation
```

---

# 16. 如果资源有限，只补三项

如果目前只能继续做三个工作，建议严格选择：

## 第一优先级：Persistent SQLite Crash Durability

目的：

> 修复 “durable” claim 当前最大的证据漏洞。

## 第二优先级：Attempt–Commit 主实验统计与语义清洗

目的：

> 把新论文最核心的 120-run experiment 做成 reviewer 难以攻击的主证据。

## 第三优先级：Minimal Real-Model Bridge 或降级 Model-Compromise Wording

二选一即可。

不需要完整三模型矩阵。

---

# 17. 最终希望达到的论文风险结构

目标不是继续保持：

> “没有真实模型，所以论文缺少核心实验。”

而是变成：

> **“这是一个以 effect-level enforcement 为核心的 security-systems paper；真实 LLM diversity 属于 external-validity limitation，而不是机制正确性的前提。”**

这样才能真正完成这次论文 pivot。

---

# 18. 建议直接给 Agent 的下一条任务

建议下一步不要要求 Agent 继续执行旧 P0 三模型矩阵，而是给出如下执行方向：

> **先完成 claim–evidence audit → SQLite persistent durability → unsupported fail-closed audit → minimal real-model bridge feasibility check → submission-readiness report。**

要求 Agent：

1. 不恢复旧的三模型大矩阵作为默认目标；
2. 优先修复论文核心 claim 的证据漏洞；
3. 不因真实模型不可用而停止其余工作；
4. 对所有无法支持的 wording 主动降级；
5. 最终重新输出投稿 readiness、剩余 P0/P1/P2 和 reviewer attack surface。
