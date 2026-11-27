# 评测方案（Evaluation Plan）

本文固化 RepoFix 的测试集、指标体系、实验方法与命令，用于产出可复现、带置信区间的评估数字，支撑简历中的量化结论。

## 1. 测试集（评估集）

评估集分三层，当前可执行的是核心注入集；其余两层为扩展。

### 1.1 核心注入集（Core，当前 30 条）

5 套 fixture 仓库、各 6 个注入故障，均由 `evals/core_cases.py` 定义，每个含公开测试、独立隐藏测试、回归测试与 issue 描述。

| fixture | 领域 | 用例 |
|---|---|---|
| numberkit | 数值逻辑 | clamp、average、pages、discount、decimal、cross_file |
| textkit | 文本处理 | slug、stable_unique、prefix、tokens、import、syntax |
| collectionkit | 集合/数据结构 | chunk、flatten、unique_by、index_by、sort_names、merge_config |
| stringkit | 字符串算法 | reverse_words、is_palindrome、count_vowels、truncate、camel_to_snake、common_prefix |
| algokit | 基础算法 | binary_search、fibonacci、gcd、rotate、running_total、two_sum |

**故障类型（6 类）**：算术/公式、边界/条件、文本/编码语义、数据结构语义、跨文件/结构、导入/语法。

**难度分层（3 档）**，用于报告分层成功率：

- **L1 单函数局部**：一处 helper 内的局部改写（clamp、average、pages、discount、decimal、slug、tokens、chunk、flatten、unique_by、index_by、merge_config、reverse_words、count_vowels、truncate、camel_to_snake、common_prefix、binary_search、fibonacci、gcd、rotate、running_total、two_sum）。
- **L2 跨文件协同**：需同时改 helper 与调用方（cross_file）。
- **L3 语义敏感**：公开测试通过但语义仍可能错，靠隐藏测试兜底（prefix 的 casefold、is_palindrome 的 Unicode 清理、sort_names 的稳定排序、stable_unique 的保序）。

### 1.2 过拟合对抗集（Anti-overfit，用于指标 E）

不依赖模型：对每个核心用例构造一个「能通过公开测试、但语义错误」的补丁，提交给同一套验收，预期被独立隐藏测试 100% 拒绝。用于证明「独立测试不是公开测试的同义重复」。

### 1.3 真实仓库集（Real-world，roadmap）

挑 2–3 个真实开源 Python 仓库的历史 bug，各配可运行环境、公开测试与独立测试。外部有效性最好、成本最高，暂缓。

## 2. 指标体系（五组）

### A. 修复效果（Effectiveness）

| 指标 | 说明 |
|---|---|
| verified rate | 通过四段验收的任务占比，即 pass@1 |
| Wilson 95% CI | 小样本必须报区间，不报裸百分比 |
| 分层成功率 | 按故障类型、按难度（L1/L2/L3）分别统计 |
| cases_any_verified | 至少一次成功的故障数 / 总故障数 |
| 失败分类 | verification_failed / not_reproduced / budget_exhausted / retry_wait / paused_provider 各自占比 |

### B. 效率（Efficiency）

| 指标 | 说明 |
|---|---|
| 步数 | 工具调用步数的 median / p95 |
| token | input / output / total 的 median（配单价后换算成本） |
| 墙钟时延 | 每任务墙钟秒数的 median / p95 |

### C. 相对基线（vs 单轮 LLM）

- 单轮修复成功率（同一模型、同一评估集、同一四段验收、同 token 预算约束）。
- Δ 成功率 = agent verified rate − single-shot verified rate（百分点）。

### D. 消融（Ablation）

- 压缩 on/off：median total token 与 verified rate 的对比；「降低 X%」= (no_compact − full) / no_compact，仅在成功率不显著下降时才有意义。
- 检索 on/off：同上，衡量结构化检索的贡献。

### E. 可靠性（Harness 可信度）

- 独立测试拦截率：过拟合补丁被拒绝的比例（目标应为 100%）。
- 基线复现稳定性：not_reproduced 占比（应接近 0，若高说明评测集有 flaky 用例）。
- 错误归类正确性：限流记为 retry_wait、检查器配置错误记为 environment_blocked，而非 verification_failed。

## 3. 实验清单与命令

### 3.1 主基准（指标 A、B）

```powershell
# Scripted（验引擎，不耗模型额度）
python -m evals.benchmark --backend local --allow-local --repeats 1
# Live（真实模型，产出 A/B 全部指标）
python -m evals.benchmark --backend local --allow-local --live --repeats 2 --output eval-results/benchmark-live-glm47-30x2.json
```

### 3.2 单轮基线（指标 C）

```powershell
python -m evals.baseline_single_shot --backend local --allow-local --repeats 1 --output eval-results/single-shot-glm47.json
```

与 3.1 的 live 结果同表对比，得到 Δ 成功率。

### 3.3 Token 消融（指标 D）

```powershell
python -m evals.ablation --backend local --allow-local --repeats 1 --output eval-results/ablation-glm47.json
```

内部依次跑 full / no_compact / no_retrieve 三种配置，输出每种配置的 median token 与 verified rate。

### 3.4 过拟合拦截（指标 E，已实现）

```powershell
python -m evals.overfit_guard --backend local --allow-local
```

对 10 个代表性用例注入「公开测试能过但语义错误」的硬编码补丁，报告目标测试通过数 vs 独立测试拒绝数。该实验不依赖模型额度。已跑结果：公开测试 10/10 通过、独立测试 10/10 拒绝，见 `eval-results/overfit-guard.json`。

## 4. 报告模板

每份报告 JSON 至少包含：`mode`、`model`、`backend`、`repeats`、`scope`（含测试集版本与范围声明）、`summary`（指标 A/B）、`tasks`（逐任务明细）。范围声明必须写明「人工注入故障、分布内验收、不代表真实仓库修复率」。

## 5. 简历话术映射

| 简历表述 | 来源指标 | 数据要求 |
|---|---|---|
| 覆盖 X 个仓库 / X 类故障 / X 任务 | 测试集定义 | 如实写「5 套 fixture、6 类故障、30 任务」 |
| 独立测试验证成功率达 X% | A. verified rate | live 全量 + CI |
| 相比单轮 LLM 提升 X 个百分点 | C. Δ 成功率 | single-shot 对照 |
| 检索与压缩降低 Token X% | D. 消融 | ablation 对照，成功率不降 |

所有百分比必须带样本量与 95% CI，禁止把 Scripted 结果或 21/60 等中断结果写成模型修复率。
