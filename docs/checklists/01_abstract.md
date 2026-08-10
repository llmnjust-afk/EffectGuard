# 摘要（Abstract）Checklist

> **核心定位**：Abstract 是 Introduction 的**浓缩映射**——Introduction 的一段 → Abstract 的一句话。
> 最致命的错误不是句子写得不好，而是**逻辑链断裂**：讲完问题就直接跳到"In this paper, we propose…"，读者看不到"为什么你的做法能解决这个问题"。

---

## 一、Abstract 的逻辑骨架（必须遵守的 5 步结构）

Abstract 本质上是一条**完整的论证链**，每一步都不能跳过：

```
① 背景/问题定义
      ↓  （为什么这个问题重要 / 现有方法的不足）
② 挑战/Gap
      ↓  （面对这个 gap，大致的解题思路是什么）
③ 思路衔接（Bridge）    ← 最容易被跳过的一步！
      ↓  （基于这个思路，我们具体做了什么）
④ 方法与贡献（In this paper…）
      ↓  （效果如何）
⑤ 关键结果 / 意义
```

### 为什么 ③ 不能省？

大多数弱 Abstract 的结构是：

> ❌ "问题 X 很重要…现有方法有 Y 不足…**In this paper, we propose Z.**"

读者的内心反应：**"为什么是 Z？为什么不是别的？Z 和 Y 的关系是什么？"**

加入 Bridge 后：

> ✅ "问题 X 很重要…现有方法有 Y 不足…**我们观察到 / 注意到 / 关键 insight 是…** 基于这一思路，**in this paper, we propose Z.**"

这条 Bridge 让读者在心理上**接受了 Z 的动机**，后面的贡献列表才显得合理。

---

## 二、逐步 Checklist

### Step 1：背景与问题（1–2 句）

- [ ] 在 **1–2 句之内** 让目标读者知道论文处理的是什么领域/场景的什么问题。
- [ ] 是否避免了过于宽泛的开头？（如 "Deep learning has achieved great success…"——这对读者没有信息）
- [ ] 背景句是否直接指向本文要解决的**具体问题**，而非泛泛介绍整个领域？

### Step 2：挑战 / 现有不足（1–2 句）

- [ ] 是否明确指出了 **gap**：现有方法做不到什么？或存在什么关键限制？
- [ ] Gap 的表述是否**具体可验证**？（"效果不太好" vs "在 XX 场景下精度下降 30%"）
- [ ] 是否避免了攻击性过强的措辞？（"Previous work is fundamentally flawed" → 改为客观陈述局限）

### Step 3：思路衔接 / Bridge（1 句，核心！）

- [ ] ⚠️ **是否存在从"问题/gap"到"In this paper"之间的逻辑过渡？**
- [ ] 这句衔接是否回答了读者的隐含问题：**"你凭什么认为自己的做法能解决上面说的问题？"**
- [ ] 常见的 Bridge 句式（参考，不限于此）：
  - "We observe that…（关键 observation / insight）"
  - "Our key insight is that…"
  - "To address this, we draw on the idea that…"
  - "Motivated by…, we…"
- [ ] Bridge 是否**简洁有力**？（一句即可，不要展开成一段）

### Step 4：方法与贡献（2–3 句）

- [ ] "In this paper, we propose/present…" 是否紧跟在 Bridge 之后，形成自然过渡？
- [ ] 方法描述是否突出了**核心机制 / 与众不同之处**，而非罗列技术细节？
- [ ] 若有多个贡献点，是否按**重要性递减**排序？
- [ ] 是否避免了**过度技术化**？（Abstract 面向广义读者，细节留给正文）

### Step 5：关键结果 / 意义（1–2 句）

- [ ] 是否给出了**量化结果**（如具体数字、提升百分比、排名）？
- [ ] 结果是否与 Step 2 的 gap 形成**呼应**？（你声称解决了 Y 问题，结果得支持这一点）
- [ ] 是否避免了夸大？（"state-of-the-art" 需有数据支撑，"significant" 需谨慎使用）
- [ ] （可选）最后一句是否暗示了更广泛的意义或适用范围？

---

## 三、整体质量检查

### 篇幅与密度

- [ ] 总字数是否在 **150–250 词**之间？（具体上限参照目标期刊/会议要求）
- [ ] 每句话是否都**承载了不可删除的信息**？（删掉后论证链会断）
- [ ] 是否消除了**套话和废词**？（"It is widely acknowledged that…" "Recently, …has attracted increasing attention"）

### 自洽性

- [ ] Abstract 中提到的所有方法名称/术语是否与正文**完全一致**？
- [ ] Abstract 中的数字（精度、提升幅度）是否与正文表格**可核对**？
- [ ] Abstract 是否**不包含**正文中找不到的 claim？

### 独立可读性

- [ ] 不看正文，**仅读 Abstract 是否能理解**论文做了什么、为什么、效果如何？
- [ ] 是否避免了需要看正文才能理解的**缩写或符号**？（首次出现须展开全称）
- [ ] 是否避免了引用文献编号？（Abstract 通常不含 `[1]` 这种引用）

---

## 四、与 Introduction 的映射关系

Abstract 的每一步应严格映射到 Introduction 的对应段落：

| Abstract 步骤 | Introduction 对应段落 | 映射要求 |
|:---:|:---|:---|
| ① 背景/问题 | Introduction 第 1 段：铺设场景与问题 | 信息一致，Abstract 更浓缩 |
| ② 挑战/Gap | Introduction 第 2–3 段：相关工作的不足 | Gap 描述口径一致 |
| ③ Bridge | Introduction 第 3–4 段：本文切入角度 | 核心 insight 遥相呼应 |
| ④ 方法/贡献 | Introduction 贡献段（或 §1 最后） | 贡献列表一一对应 |
| ⑤ 结果/意义 | Introduction 末尾或 Results 摘要 | 数字可核对 |

> **自检方法**：把 Abstract 和 Introduction 并排放，逐句检查是否每句都能找到对应段落。如果 Abstract 里有一句在 Introduction 中找不到对应展开，要么 Abstract 写多了，要么 Introduction 漏了。

---

## 五、Agent 行为规范

| 场景 | Agent 应做 |
|------|-----------|
| 用户请求写 Abstract | 先确认 Introduction 是否已基本成型；若无，建议先写 Introduction 再回来浓缩 |
| 用户给出 Abstract 初稿 | 按 5 步结构逐步审查，**重点检查 Bridge 是否存在** |
| 用户 Abstract 缺少 Bridge | **明确指出**并给出 1–2 个 Bridge 句式建议，附理由 |
| 审查 Abstract 与正文一致性 | 核对贡献点、方法名、数字是否与 `正文/` 中一致 |
| 全文终审 | 最后再过一遍 Abstract，确保与最终版正文数据同步 |

---

## 六、常见反面模式

| 反面模式 | 问题 | 修复方式 |
|----------|------|---------|
| 缺少 Bridge：问题→直接 "In this paper" | 读者不知道动机，贡献显得无根据 | 插入 1 句 observation / insight / motivation |
| 开头太泛："X has been widely studied" | 浪费 Abstract 最宝贵的前 20 词 | 直接切入本文聚焦的具体问题 |
| 贡献罗列但无主次 | 读者记不住，无法抓住核心 | 按重要性排序，最多列 3 个 |
| 结果只说 "outperforms baselines" 无数据 | 缺乏说服力 | 加具体数字或百分比 |
| 用了正文缩写但未展开 | 读者读不懂 | 首次出现写全称 |
| Abstract 包含引用编号 [1] | 不符合大多数期刊规范 | 删除引用编号，改为描述性表述 |

---

## 七、模板参考（仅供理解结构，不鼓励生搬硬套）

```
[① 背景/问题] <1–2 句描述问题场景与重要性>.
[② Gap] However, existing approaches <具体不足>.
[③ Bridge] We observe / note that <关键 insight 或 motivation>.
[④ 贡献] In this paper, we propose <方法名>, which <核心机制>.
Specifically, <贡献点 1>; <贡献点 2>; <贡献点 3>.
[⑤ 结果] Experiments on <数据集/场景> show that <方法名>
achieves <具体数字>, outperforming <基线> by <幅度>.
```

> ⚠️ 此模板仅用于帮助新手**理解结构**。好的 Abstract 应该在结构明确的前提下用**自然流畅的语言**而非机械填空。
