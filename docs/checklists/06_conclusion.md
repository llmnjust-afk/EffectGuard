# 结论（Conclusion）Checklist

> **核心原则**：Conclusion 不是 Abstract 的复读机。它必须在总结的基础上**提供新的信息量**——让读者读完后不仅回顾了全文，还获得了**对未来的想象**。
>
> 一个没有新信息量的 Conclusion，读者会跳过；一个有 future work 展望的 Conclusion，读者会记住你的方法有更大的潜力。

---

## 一、Conclusion 的双重任务

| 任务 | 占比 | 说明 |
|:---:|:---:|:-----|
| **总结** | ~60% | 回顾问题、方法、核心结果——但要比 Abstract 更凝练、更有"盖棺定论"的感觉 |
| **新信息** | ~40% | Future work / 更大愿景——解决了当前问题之后，方法能做什么更大的事 |

> ⚠️ 如果 Conclusion 只有总结没有新信息，信息密度约等于零（读者已经知道了所有内容）。如果只有展望没有总结，读者会觉得收不住。**两者缺一不可**。

---

## 二、推荐结构（3 段式）

```
Conclusion
  ├── 第 1 段：总结回顾（问题 → 方法 → 核心结果）
  │            "我们做了什么，为什么有效，效果如何"
  │
  ├── 第 2 段：Future Work + 更大愿景（新信息量！）
  │            "解决了 XX 之后，方法可以 → YY → 变得更全能"
  │
  └── （可选）第 3 段：一句话收束
               "我们相信 XX 将为 YY 领域提供新的可能"
```

---

## 三、逐段 Checklist

### 第 1 段：总结回顾

**目标**：用 3–5 句话，让读者回顾全文的核心贡献——但措辞要比 Abstract 更**成熟、更确定**（因为已经有实验支撑了）。

- [ ] 是否用 1 句话重申了**问题**？（本文要解决什么）
- [ ] 是否用 1–2 句话概括了**方法的核心思路**？（怎么解决的，核心 insight 是什么）
- [ ] 是否用 1–2 句话提到了**最关键的实验结果**？（用一个具体数字或结论性表述）
- [ ] 是否比 Abstract **更凝练**？（Conclusion 的总结应该更短、更精,不是把 Abstract 再展开一遍）
- [ ] 措辞是否从 Abstract 的"我们提出…"变成了**"实验表明…"** 的语气？（因为到 Conclusion 时，你已经有证据了）
- [ ] 是否避免了**引入新的技术细节**？（Conclusion 不是补充 Method 的地方）

#### Abstract vs Conclusion 的语气对比

```
Abstract（还没证明时，是 claim）：
"We propose XX, which achieves YY by ZZ."

Conclusion（已经证明了，是 conclusion）：
"We have demonstrated that XX effectively addresses YY,
achieving ZZ as validated by extensive experiments on …"
```

---

### 第 2 段：Future Work + 更大愿景 🔴 新信息量的来源

**目标**：告诉读者——**如果把当前方法推到极致 / 解决了剩余问题，会发生什么激动人心的事**。

- [ ] 是否指出了方法**当前的局限**可以如何被克服？（呼应 Discussion 的 Limitation）
- [ ] 是否描绘了克服局限后的**更大图景**？（"一旦解决了 XX，方法就能推广到 YY"）
- [ ] Future work 是否**具体、可执行**？（不是"未来我们会继续研究"这种空话）
- [ ] 是否暗示了方法的**可扩展性 / 通用性**？（让读者觉得这不只是一个 benchmark 上的工作）
- [ ] 是否有一个**让人兴奋的终极愿景**？（方法的潜力天花板在哪里）
- [ ] 是否与 Experiments 中的**画饼图**形成呼应？

#### Future Work 的信息量层次

```
由低到高：

Level 0（无信息量 ❌）：
"In the future, we plan to further improve our method."

Level 1（有方向但无细节）：
"Future work includes extending our method to XX scenario."

Level 2（有方向 + 有逻辑 ✅）：
"Our method currently requires YY, which limits its applicability to ZZ.
By incorporating AA technique, this constraint can be relaxed,
enabling the method to handle a broader range of BB scenarios."

Level 3（有愿景 + 有说服力 ✅✅）：
"With the ability to handle ZZ (as shown in Fig. X),
our approach opens the door to CC applications.
We envision that by combining with DD paradigm,
the method could serve as a general-purpose EE framework,
significantly advancing the state of FF."
```

---

### （可选）第 3 段：一句话收束

- [ ] 是否用一句**有力的收束语**结尾？
- [ ] 收束语是否**积极、前瞻**？（不要以局限结尾，要以潜力结尾）
- [ ] 是否避免了过度自夸？（"革命性的…改变了…" → 让读者自己判断）

#### 收束语参考

```
✅ 自信但有分寸：
"We believe that [核心思路] provides a promising direction
for [更大领域], and hope this work inspires further exploration
in [具体方向]."

❌ 过度自夸：
"Our method will revolutionize the field of XX."

❌ 过度谦虚 / 消极收尾：
"Despite many limitations, we hope this work is somewhat useful."
```

---

## 四、Conclusion 与全文各部分的呼应

| Conclusion 内容 | 应呼应 | 检查要点 |
|:---:|:---|:---|
| 问题回顾 | Introduction §3 的问题定义 | 问题描述口径一致 |
| 方法概括 | Introduction §5 + Method | 方法名称/核心机制一致 |
| 结果提及 | Experiments Table 1 | 数字可核对 |
| 局限 & Future Work | Discussion Limitation + 画饼图 | 局限描述一致，future work 是 limitation 的延伸 |
| 更大愿景 | Introduction §1 的背景 | 首尾呼应，从领域大问题出发，以领域大愿景结束 |

> **自检**：Introduction 第 1 段（领域背景）和 Conclusion 最后一段（愿景）并排读——是否形成了一个**从打开到收拢再到展望**的完整弧线？

---

## 五、常见反面模式

| 反面模式 | 问题 | 修复方式 |
|----------|------|---------|
| **复读 Abstract** | 一字不差地重复，零信息增量 | 更凝练 + 用"已验证"的语气 + 加 future work |
| **只有总结，没有新信息** | 读者跳过，Conclusion 形同虚设 | 必须加 future work 和愿景 |
| **只有展望，没有总结** | 读者不知道全文做了什么就被带去想象未来 | 先总结再展望 |
| **Future work 太空泛** | "我们会继续研究" 没有信息量 | 指出具体方向 + 克服什么局限 + 带来什么新能力 |
| **以局限/消极语句结尾** | 读者最后印象是"这方法不行" | 局限放中间，最后以潜力/愿景收尾 |
| **引入新技术细节** | Conclusion 不是补充 Method 的地方 | 移到 Method 或附录 |
| **过长**（超过半页） | Conclusion 应精炼 | 压缩到 1/3 页左右 |

---

## 六、Agent 行为规范

| 场景 | Agent 应做 |
|------|-----------|
| 用户请求写 Conclusion | 先确认 Abstract、Introduction、Experiments 都已完成；Conclusion 应该是**最后写的**部分 |
| 用户的 Conclusion 只是总结 | **明确指出缺少 future work**，帮助从 Limitation 中推导出方向和愿景 |
| 用户的 Future Work 太空泛 | 帮用户具象化：解决什么问题 → 带来什么新能力 → 通向什么更大目标 |
| 用户的 Conclusion 太长 | 帮助压缩到 **3 段以内**，每段 3–5 句 |
| 审查与全文一致性 | 核对问题描述、方法名、数字与 Abstract/Introduction/Experiments 是否一致 |
| 审查首尾呼应 | Introduction §1 和 Conclusion 末段是否形成弧线 |

---

## 七、Conclusion 结构速查

```
┌──────────────────────────────────────────────────┐
│  第 1 段：总结回顾                                 │
│  ▸ 问题（1 句）                                    │
│  ▸ 方法核心思路（1–2 句）                           │
│  ▸ 关键结果（1–2 句，已验证的语气）                  │
├──────────────────────────────────────────────────┤
│  第 2 段：Future Work + 愿景  ← 新信息量！         │
│  ▸ 当前局限如何克服（呼应 Limitation）               │
│  ▸ 克服后能做什么更大的事                           │
│  ▸ 方法的天花板 / 通用性展望                        │
├──────────────────────────────────────────────────┤
│  （可选）收束语                                     │
│  ▸ 一句话，积极前瞻，不自夸不消极                    │
└──────────────────────────────────────────────────┘
```
