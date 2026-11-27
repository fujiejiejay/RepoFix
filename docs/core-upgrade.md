# RepoFix 单 Agent 核心能力升级

日期：2026-11-25。本轮完善六项核心能力，不新增多 Agent。

## 工作流

```mermaid
flowchart TD
    A[固定源码与环境] --> B[重复复现]
    B --> C[结构化故障分析]
    C --> D[AST 上下文检索]
    D --> E[临时调查计划]
    E --> F[单 Agent 选择工具]
    F --> G[确认计划 / 读查代码 / 修改 / 测试 / 回滚]
    G --> F
    F -->|提交| H[候选快照与策略校验]
    H --> I[目标测试 → 回归 → Ruff/mypy]
    I -->|公开失败| J[原失败与新回归差异]
    J --> F
    I -->|公开通过| K[独立测试，仅最终验收]
    K --> L[证据与补丁报告]
```

`graph/nodes/` 继续一节点一文件，新增 analyze_failure、retrieve_context、plan_repair、reflect_failure。日志解析、AST 索引、候选评分和回滚均由程序完成。

## 六项实现

1. 模型可靠性：格式错误最多两次纠正；原始 tool_call_id 与结果匹配；HTTP、网络和协议错误分层。429/5xx/网络临时故障保存冷却时间，worker到期继续，最多三次自动重试。所有收到响应的尝试先记录usage再校验动作，未知用量明确标记；进程在HTTP与检查点之间崩溃时仍可能产生无法精确计量的账单。
2. 故障分析：提取异常类型、项目与第三方帧、失败测试、收集错误和证据行。区分源码错误、依赖环境问题、超时和未知；同一基线重复复现，不稳定则停止。长进程日志保留头尾约80KB，中间截断有标记。
3. 上下文：根据报错、目标测试和符号建立AST定义、静态引用与两跳导入邻域；排序并分配片段预算。默认片段预算18,000字符，源码和日志可分页读取。消息压缩只删除完整工具交互，压缩前归档消息；动态调用关系不宣称完整解析。
4. 规划：先保存明确标注provisional的调查计划。在线模型必须通过update_plan确认假设、现有文件/日志证据、目标文件、步骤和验证方式，再编辑计划内文件。计划逐版本保存；追加目标文件需更新计划，不存储私有思维链。
5. 补丁：保存每轮changes、diff、hash、父版本、计划版本及公开验证结果。rollback_patch可以恢复baseline、best或历史hash；回滚后可暂停并在新worker继续。重复候选直接停止，两轮无可见进展停止；best只根据公开验证选择。
6. 验证：干净基线重放 → 目标pytest → 回归pytest → 登记的Ruff/mypy → 独立测试。区分原失败解决、新回归、缺失/跳过测试及检查器错误；检查器未安装/配置不可执行不能算通过。源码收集错误身份与正常测试身份分别处理。

报告包含诊断证据、计划版本、候选历史、测试结果、用量不确定性和最终diff。API返回diagnosis、plan、context_refs、attempts、feedback、provider_error、next_retry_at；前端兼容新暂停状态。

## 启用检查器

在服务端 `config/repositories.json` 的对应仓库条目增加：

```json
"checks": [
  {"kind": "ruff", "paths": ["src"]},
  {"kind": "mypy", "paths": ["src"]}
]
```

每种检查器只能登记一次，可在paths内合并路径；路径必须为仓库内相对路径，不支持模型提供任意命令。Ruff/mypy读取仓库自带配置，Agent无权修改配置。Windows绑定卷的可执行位与Linux仓库不同，应由仓库维护者明确适用的Ruff规则；本轮fixture显式选择E4/E7/E9/F，包含F401拦截验收。

Docker runner已包含固定版本pytest9.1.1、ruff0.17.6、mypy1.19.1。目标仓库有其他依赖时需要预先准备环境镜像。本地受信模式可安装 `python -m pip install -e ".[dev,checks]"`。现有.env无需增加字段；重启API和worker加载新代码。

## 验收与复现

在项目根目录执行：

```powershell
python -m pytest -q -p no:cacheprovider
python -m evals.core_acceptance --backend docker --output eval-results/core.json
```

后一个命令执行五套小型fixture仓库、30个独立注入故障的Scripted验收，覆盖数值逻辑、文本边界、集合边界、字符串算法、基础算法、嵌套合并、跨文件、内部导入和源码语法收集失败。动作是预设的；独立测试不传给Agent，结果仅说明系统闭环可运行。

模型配置后可运行 `python -m repofix.cli demo --live --backend docker`。常驻 `python -m repofix.worker` 会领取到期retry_wait；`--once`只处理一次领取，不等待冷却。暂停任务可通过现有API/UI恢复，预算不重置。

最新实测见core-acceptance.json。程序回归、Scripted故障验收和真实模型效果分别报告；本轮真实模型返回429，不据此声称升级后的真实模型修复成功率。

## 后续边界

真实历史故障、30～50题跨仓库评测、同模型预算的基线/消融比较、真实GitHub发布、PostgreSQL部署及多租户能力尚未验收。本轮不包含多Agent、长期记忆或前端重写。

## 本轮最终结果

- D盘交付版本在原datapilot环境：96项测试通过，55.84秒，无跳过。
- Docker：12/12人工注入故障闭环通过；跨文件任务依次通过目标、回归、Ruff、mypy、独立测试。
- Ruff/mypy均通过正确源码，并拒绝未使用导入/返回类型错误；工件文件名在Windows可正常落盘。
- 不修改PATH直接启动Docker分页样例：公开4项、独立5项通过；修正Docker Desktop已安装但进程PATH未刷新的定位问题。
- 真实模型连续4次429/1305，三次自动退避重试后暂停，没有发生源码修改；用量未知单列。
- .env与历史数据保留；源码ZIP排除密钥、运行数据和缓存。
