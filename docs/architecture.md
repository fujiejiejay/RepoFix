# 架构与源码阅读顺序

## 文件结构

```text
repofix/
├─ pyproject.toml
├─ .env.example
├─ config/repositories.json       # 服务端信任配置，API不能任意指定路径/测试命令
├─ src/repofix/
│  ├─ domain/models.py           # 请求、预算、动作、测试证据、任务记录
│  ├─ config.py                  # 环境变量和仓库登记
│  ├─ analysis/
│  │  ├─ diagnosis.py            # 异常、项目帧、失败身份与日志证据
│  │  ├─ context.py              # AST 索引、两跳 import 邻域、片段预算与消息压缩
│  │  └─ feedback.py             # 可见失败差异和候选评分
│  ├─ persistence/store.py       # SQLite/PostgreSQL、任务租约、事件与节点检查点
│  ├─ broker.py                  # 可选 Redis Streams 派发与 Pub/Sub 事件唤醒
│  ├─ execution/
│  │  ├─ workspace.py            # 固定源码、允许路径、补丁导出与干净重放
│  │  ├─ process.py              # 超时、取消、输出限制、干净环境变量
│  │  └─ testing.py              # 本地/Docker测试、JUnit解析
│  ├─ models/provider.py         # 在线工具调用和明确标注的Scripted测试适配器
│  ├─ tools/repository.py        # 文件阅读、搜索、AST符号、编辑、测试、Diff
│  ├─ services/
│  │  ├─ tasks.py                # 创建、领取、心跳、图执行、失败与暂停
│  │  └─ execution.py            # 图Runtime Context、预算与证据写入
│  ├─ graph/
│  │  ├─ build.py                # 只注册节点与连边
│  │  ├─ state.py                # 只传运行ID和路由，不复制完整任务正文
│  │  └─ nodes/
│  │     ├─ prepare_workspace.py
│  │     ├─ reproduce_failure.py
│  │     ├─ analyze_failure.py
│  │     ├─ retrieve_context.py
│  │     ├─ plan_repair.py
│  │     ├─ collect_context.py
│  │     ├─ decide_action.py
│  │     ├─ execute_action.py
│  │     ├─ validate_patch.py
│  │     ├─ verify_patch.py
│  │     ├─ review_verification.py
│  │     ├─ reflect_failure.py
│  │     └─ write_report.py
│  ├─ integrations/github.py     # Webhook、日志、Git对象与草稿PR
│  ├─ api/app.py                 # HTTP、鉴权、SSE与静态页面
│  ├─ web/                      # 无需Node构建的离线前端
│  ├─ cli.py
│  └─ worker.py
├─ examples/demo_shop/           # 可信、故意带缺陷的样例源码
├─ examples/private_checks/      # 独立验收测试；不会出现在Agent工作区
├─ evals/run.py
├─ tests/
├─ docker/runner.Dockerfile
├─ compose.yaml                 # 可选PostgreSQL基础设施
└─ docs/
```

## 节点交接

主图用Runtime注入Execution。每个节点从同一Run记录读取任务、修改结果，并通过checkpoint原子保存payload、next_node和事件。LangGraph负责显式连线；本项目自己的数据库检查点负责恢复，未使用LangGraph Saver，也不将SQLite当成分布式消息队列。

入口根据next_node恢复。prepare固定基准与镜像；reproduce在两个新副本重复测试，正常测试要求失败身份稳定，源码收集错误另外检查错误类型和项目文件稳定。analyze_failure保存结构化诊断，retrieve_context提供相关源码片段，plan_repair生成明确标注的临时调查计划，collect_context组装初始证据。

同一个模型通过decide_action选择工具，通过update_plan确认有证据的计划后才可编辑计划内源码。finish进入validate_patch，记录候选hash、父版本和计划版本；验收从base重新应用源码补丁，依次运行目标测试、回归测试、登记的Ruff/mypy和独立检查。公开失败进入reflect_failure，可修改或rollback_patch；独立检查只用于最终验收，失败即停止，不作为调参反馈。

代码定位采用纯文本搜索与Python AST，后续可替换为rg索引/语言服务。没有为了凑技术栈引入向量库、多Agent角色或任意Bash。

## 持久化与恢复语义

- 任务创建时保存完整仓库配置与固定源码版本。快照仓库使用内容摘要，Git仓库使用固定40位提交。
- 数据库claim通过条件更新竞争，worker周期续租。所有checkpoint写入同时检查owner和lease_until，过期worker不能提交状态。
- 节点之间原子检查点；节点内部外部操作按至少一次执行处理。替换源码检查old/new以支持幂等重放；测试重跑在新副本中执行。
- 崩溃后，租约到期由worker从next_node继续。中断模型调用的实际供应商用量可能未知，不宣称外部请求exactly-once或账单精确一致。
- cancelled由数据库单独保存，不会被旧payload覆盖。取消在执行进程轮询、节点边界检查；在线HTTP调用最多等待客户端超时后退出。
- 启用REPOFIX_REDIS_URL时，Redis只做派发唤醒（Streams的XADD/XREADGROUP/XACK/XAUTOCLAIM）和事件唤醒（Pub/Sub）；真正领取仍由数据库条件更新和租约fencing决定。消息丢失、重复或Redis不可用时回退数据库轮询，SSE事件游标仍以数据库事件表为准。
- 协议错误最多纠正2次，然后paused_protocol；认证/配置错误为paused_configuration。临时网络、429和5xx进入retry_wait，保存next_retry_at，worker到期领取，最多自动重试3次后paused_provider。手动resume也遵守冷却时间，任务预算不清零。
- Run新增字段都有默认值，旧payload可继续读取。复用原数据库表，next_retry_at保存在payload中；节点仍由本项目的SQL检查点恢复。

## 信任边界

控制面拥有模型与GitHub密钥；模型只能调用已注册工具。测试代码只获得临时源码副本。默认Docker测试器禁网、非root、只读源码、移除capabilities、设置资源和超时；执行容器不包含宿主Docker socket与provider凭据。

local后端需要显式允许，只用于信任的代码和本仓库样例；清除环境变量不构成安全沙箱。Docker开发隔离也不等于能安全运行任意恶意多租户代码，此用途应采用独立执行机器或更强隔离。

测试配置、基准源码、独立测试位于Agent工作区之外。每个测试在临时副本运行，测试副作用不回写工作区；最终验收检查源码允许路径和基准hash。测试完整性校验与人工补丁审查都应保留，测试通过不是通用正确性证明。

## 已实现与扩展边界

当前实现受控仓库修复闭环、API、界面、worker、模型适配、GitHub入口与发布。原3项样例之外，增加五套小型fixture仓库的30个人工注入故障。它们用于系统验收，不代表真实仓库泛化效果或模型准确率。Docker、模型的本轮实测状态见core-acceptance.json；PostgreSQL已在本地PG 17容器验收，真实GitHub仍未集成验收。不自动安装未知依赖、不修复CI配置、不自动合并PR、不提供企业多租户身份体系。


## 2026-11-25 集成验收更新

Docker与真实模型已进行后续验收，最新状态以[集成验收记录](live-acceptance.md)为准，前文的首次交付状态保留作历史记录。
