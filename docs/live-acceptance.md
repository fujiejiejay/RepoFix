# Docker 与真实模型验收

日期：2026-11-25。项目：D:\RepoFix。

## Docker

- Docker 客户端与服务端 29.9.3，Linux/x86_64，WSL 2。
- runner 已构建，三个确定性容器修复样例 3/3 通过。
- 实测 UID=1000、源码只读、网络关闭、无模型/GitHub密钥。
- Docker Hub连接超时后，通过镜像服务按AWS官方Python镜像的同一SHA256下载基础镜像。
- 本项目镜像 repofix-python:local 已保留，无需再次构建即可运行自带样例。

## 真实模型

模型：glm-4.7-flash。使用真实API与自主工具选择，没有脚本替代。

| 样例 | 状态 | 工具步数 | 候选补丁 | 公开/独立通过数 |
|---|---|---:|---:|---|
| pagination | verified | 5 | 1 | 4/5 |
| discount | paused_provider | 4 | 0 | —/— |
| slug | paused_provider | 4 | 0 | —/— |

限流任务保留原基线、补丁工作区、工具历史与累计预算，可通过工作台续跑。
验收中对已有任务最多续跑3次，加入5秒冷却及请求间隔，没有无限重试或静默更换模型。
这三个样例不能推导企业生产准确率；因429/1305暂停的任务没有被算成代码修复失败。
Token是成功响应的记录；单价未配置时不能把显示的0费用当作实际免费。

## 已修复

- 智谱接口使用其文档支持的 tool_choice=auto，其他供应商保留指定函数策略。
- 暂停错误保留供应商代码和脱敏信息；新增两项回归测试，源码回归50项通过。
- runner支持BASE_IMAGE和PIP_INDEX_URL构建参数，不改Docker全局代理设置。
- 用户.env没有被本次代码和验收记录更新改写。

## 继续运行

在D:\RepoFix启动API和worker，查看已保存的任务：

```powershell
conda activate datapilot
cd D:\RepoFix
python -m uvicorn repofix.api.app:create_app --factory --host 127.0.0.1 --port 8000
```

另一终端：

```powershell
conda activate datapilot
cd D:\RepoFix
python -m repofix.worker
```

若安装后旧终端仍找不到docker，重新打开终端以加载Docker安装时更新的PATH。
本次未连接真实GitHub或PostgreSQL，相关验收仍待完成。

## 2026-11-25 18-case 基准（glm-4.7）

故障集从 12 条扩到 18 条，新增集合库 `collectionkit`：分块边界、递归展平、保序去重、重复键覆盖、大小写排序、嵌套配置合并。模型从 `glm-4.7-flash` 切换为 `glm-4.7`（flash 端点持续返回 429/1305）。

| 指标 | 结果 |
|---|---|
| 运行规模 | 18 个故障 × 2 次 = 36 次 |
| verified | 34/36（94.4%，95% CI 81.9–98.5%） |
| 故障覆盖 | 17/18 至少一次通过 |
| 时延 | 中位 19.7s，p95 43.4s |
| 步数与 token | 平均 5.22 步；15,199 input / 961 output tokens |
| 失败分类 | 2 次 `verification_failed`，均为 `prefix` |

失败分析：模型把 `casefold()` 修成 `lower()`，公开用例 `HELLO/he` 通过，独立用例 `Straße/STRASS` 失败。隐藏测试不回流给模型，任务以 `verification_failed` 结束，没有把这次不完整修复算成成功，也没有把它算成环境问题。

```powershell
python -m evals.benchmark --backend local --allow-local --live --repeats 2
```

范围声明：18 条均为小型 fixture 仓库的人工注入故障，属于分布内验收，不能推导真实仓库修复率或生产准确率；单价未配置，报告中的 0 费用不代表免费。本节与 `eval-results/benchmark-live-glm47-18x2.json` 是故障集扩到 30 条之前的历史基准，也是当前唯一有效的正式模型指标；前文为首次 3 样例验收记录，同样保留作历史。

## 2026-11-25 30-case 扩集与中断记录

故障集从 18 条扩到 30 条，新增两套 fixture 仓库：`stringkit`（词序反转、Unicode 回文、元音计数、省略号截断、驼峰转蛇形、最长公共前缀）与 `algokit`（二分查找、斐波那契、欧几里得 gcd、列表旋转、前缀和、两数之和）。每套 6 个注入故障，仍沿用公开测试 / 独立隐藏测试 / 回归测试三段验收。

| 层级 | 结果 |
|---|---|
| Scripted 引擎（local） | 30/30 verified，中位 3.08s，平均 4.07 步 |
| Docker 引擎（禁网 / 只读 / 非 root） | 30/30 verified，145.9s |
| 单元与集成测试 | 132 passed，ruff 全过 |

`evals.benchmark --live --repeats 2` 尝试 30 故障 × 2 次 = 60 次：第 1 轮前 22 次正常（21 verified、1 次 `paused_protocol`，模型返回非法工具调用），从第 23 次 `camel_to_snake` 起连续返回 `HTTP 429 (1113): 余额不足或无可用资源包,请充值`，第 2 轮 30 次全部被拒。最终 21/60 的报告被限流污染，**不作为模型指标**；原始文件保留在 `eval-results/benchmark-live-glm47-30x2.json` 供排查。

1113 是账户余额 / 资源包耗尽，与之前 1305 的并发限流不同，不会随等待自动恢复；引擎把这类响应记为 `retry_wait` 而不是修复失败，任务不会丢失或误判。已完成的 21 次里，`stringkit` 前 5 个新故障均为 verified，`algokit` 因中断完全没有采集到模型结果。

因此当前正式模型指标仍是上一节的 **18-case 基准 34/36**；扩集后的 30 故障只有引擎层证据，尚无完整 live 成绩。引用简历数字时必须写明"18 个人工注入故障 × 2 次"，不能写成 30 个，也不能把 21/60 当作修复率。

余额恢复后执行以下命令即可补齐 30-case 正式基准（约 20 分钟）：

```powershell
python -m evals.benchmark --backend local --allow-local --live --repeats 2 --output eval-results/benchmark-live-glm47-30x2.json
```
