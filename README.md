# RepoFix：Python CI 故障修复 Agent

接收固定版本的Python仓库与失败说明，让Agent自主读取、搜索、修改源码和运行测试；候选补丁在干净环境重新应用，通过公开回归与独立测试后输出验证报告。GitHub草稿PR由独立控制面发布。

使用Python 3.11+。参考deep-research的组织方式：**图中每个节点独立一个文件，build.py只负责连线**。目录与节点说明见[架构文档](docs/architecture.md)。

2026-11-25 核心升级：保持单 Agent，补齐结构化日志诊断、AST 上下文检索、带证据的修复计划、候选补丁回滚、验证差异反馈，以及模型格式纠正和限流退避。实现与运行方式见[核心能力升级](docs/core-upgrade.md)，最新验收见[本轮验收记录](docs/core-acceptance.json)。

## 1. 安装与检查

在包含pyproject.toml的repofix目录打开终端：

```powershell
conda activate datapilot
python -m pip install -e ".[dev]"
python -m repofix.cli doctor
```

也可以创建独立虚拟环境，避免与其他项目共享依赖：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

项目不会读取或修改原deep-research和DevOpsAgent的源码与数据库。SQLite默认保存在当前目录.repofix下。

## 2. 没有Docker也能验证可信样例

```powershell
python -m repofix.cli demo --backend local --allow-local
python -m evals.run --backend local --allow-local
```

这里使用**ScriptedProvider固定动作**，验证实际子进程测试、编辑、补丁重放和独立验收。它不是在线模型，也不代表真实模型准确率。分页、折扣、文本规范化三个样例均使用真实pytest执行。

local后端只能用于自己信任的代码；它不是沙箱。示例动作只在demo/不带--live的eval入口显式启用，正常API和worker始终使用配置的在线模型，无离线规则假装成功的回退。

## 3. Docker Desktop（Windows推荐）

下载[Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/)，按官方要求配置WSL 2和硬件虚拟化，使用Linux containers。若WSL未配置，在管理员终端按系统提示执行wsl --install，可能需要重启；是否满足虚拟化条件由本机检查决定。

安装并启动后检查客户端和Server均可访问：

```powershell
docker version
docker run --rm hello-world
docker build -f docker/runner.Dockerfile -t repofix-python:local .
python -m repofix.cli demo --backend docker
```

runner镜像包含Python、pytest、Ruff和mypy；检查器须在仓库登记配置中显式启用。真实目标项目需要预先构建包含其依赖的专用镜像，并在repositories.json配置image。模型不会在运行时联网安装未知依赖。

## 4. 接入真实模型

```powershell
Copy-Item .env.example .env
```

编辑.env，填写支持Chat Completions工具调用的服务：

```dotenv
REPOFIX_MODEL=实际模型名称或接入点
REPOFIX_API_KEY=你的密钥
REPOFIX_BASE_URL=https://你的服务地址/v1
REPOFIX_BACKEND=docker
```

可选：`REPOFIX_MAX_OUTPUT_TOKENS`控制单轮输出上限（默认4096，范围256-16000）；`REPOFIX_TOOL_CHOICE`取`auto`或`required`，不设置时对智谱接口使用`auto`、其他供应商使用指定函数。

支持简单KEY=value格式；进程环境变量优先。密钥不提交Git、不传给测试容器。计费单价默认为0，表示未配置，不能据此声称免费。

```powershell
python -m repofix.cli demo --live --backend docker
python -m evals.run --live --backend docker
```

401/403/429/服务错误进入paused_provider，不切换成预置答案。修复配置后重新启动worker并调用resume接口。单次HTTP请求超时60秒；取消与预算检查不能强制撤回已发送的供应商请求。

## 5. 工作台和worker

在项目目录分别打开两个终端，使用同一环境与.env：

```powershell
python -m uvicorn repofix.api.app:create_app --factory --host 127.0.0.1 --port 8000
```

```powershell
python -m repofix.worker
```

浏览器访问http://127.0.0.1:8000。创建任务后，worker领取并执行，页面通过SSE展示节点与工具事件，可查看Diff、报告、取消任务、续跑暂停任务。API不会在请求线程里直接运行修复；只启动API不会执行任务。

默认是本地单工作区。设置REPOFIX_API_TOKEN后，任务、SSE和发布接口需要Authorization: Bearer令牌；页面令牌仅保留在内存。Webhook使用单独HMAC密钥。不要把无鉴权的默认本地服务直接暴露到公网。

CLI同样可提交和执行：

```powershell
python -m repofix.cli submit examples/task.json
python -m repofix.cli run
python -m repofix.cli show 返回的任务ID
```

## 6. 登记自己的仓库

编辑服务端config/repositories.json，路径相对于该配置文件：

```json
{
  "my-project": {
    "path": "D:/repos/my-project",
    "snapshot": false,
    "allowed_paths": ["src/"],
    "target_tests": ["tests/test_pagination.py"],
    "regression_tests": ["tests/test_common.py"],
    "hidden_tests": "D:/verification/my-project",
    "hidden_min_cases": 3,
    "image": "my-project-runner:local",
    "github": "your-account/your-repository"
  }
}
```

Git仓库默认固定到当前HEAD，也可提交40位revision；源码通过git archive读取，没有未来提交历史。独立测试目录包含自己的test_*.py，准备阶段冻结在控制面私有目录，不放入Agent可读取工作区。创建任务必须登记独立测试；若暂时没有，应先编写验收契约。

首版只允许配置目录中的.py源码改动。保护已有测试、CI、依赖与测试配置；补丁最多10文件、源码合计64KB。允许路径应为明确源码目录。支持受控中小仓库（源码快照20MB、单文件2MB限制），不应指向整个磁盘。

## 7. GitHub CI与草稿PR

配置GitHub Token和Webhook secret，登记对应仓库，订阅workflow_run：

```dotenv
REPOFIX_GITHUB_TOKEN=控制面凭据
REPOFIX_WEBHOOK_SECRET=高熵Webhook密钥
```

入口为POST /api/github/webhook。验签后只处理completed且failure、登记的同仓库head，且只接受默认分支的运行；相同repo/run/attempt只创建一个任务。配置GitHub Token时读取CI日志。目标提交必须已经存在于本地镜像仓库，可由受信的外部同步流程维护；Webhook不会给Agent开放任意git fetch。

验收完成后，显式调用POST /api/tasks/{id}/publish发布草稿PR。需要读取Actions/仓库及写Contents/Pull requests的最小必要权限，按实际Token或GitHub App安装配置授权。该适配器使用提供的Token，未实现GitHub App私钥换取安装Token的流程。

当前发布器要求验证基准仍是默认分支最新提交；过期或其他分支基准会拒绝发布。使用稳定任务分支重试、核对已有分支tree与parent，重复调用复用已有PR。项目不自动合并。

## 8. PostgreSQL（可选）

默认SQLite已经支持本地运行。需要数据库部署时：

```powershell
python -m pip install -e ".[postgres]"
docker compose up -d postgres
```

在.env设置：

```dotenv
REPOFIX_DATABASE_URL=postgresql+psycopg://repofix:local-development@localhost:6544/repofix
```

API和worker仍在宿主机运行，使用同一数据目录、配置和数据库，Docker测试工作区路径因此一致。compose.yaml只提供可选PostgreSQL，不是全系统容器编排。仓库根Dockerfile是API镜像构建入口；执行worker的Docker控制面与宿主路径映射需按部署环境单独配置。

## 9. 测试与评测

```powershell
python -m pytest -q
python -m ruff check src tests evals
python -m build --wheel --no-isolation
python -m build --sdist --no-isolation
python -m evals.run --backend local --allow-local
```

测试涵盖真实pytest修复、干净补丁重放、保留测试拒绝硬编码、路径与测试保护、执行超时/取消、模型限流暂停与恢复、租约fencing、事件游标、API鉴权、Webhook验签与发布幂等。模型/GitHub接口使用MockTransport，不消耗真实服务额度。

demo评测是3条分布内人工缺陷；`evals.core_acceptance`和`evals.benchmark`另有30条人工注入故障，覆盖五套小型fixture仓库（numberkit、textkit、collectionkit、stringkit、algokit）。Scripted模式验证引擎；live模式才记录指定模型的修复效果。应另行建设按仓库和故障族划分的开发/验证/锁定测试集，并分别报告真实历史缺陷与人工注入任务；30条仍是分布内验收，不能写成真实仓库修复率或生产正确率。扩集前的12/18条报告保留在docs与eval-results中作历史记录，引用指标时需注明对应的故障集版本。

## 10. 结果与限制

.repofix/runs/{id}/artifacts保存基线、每轮验收JSON、candidate.patch和report.md；源码工作区与固定基准在同一任务目录的不同子目录。数据库保存节点检查点和事件。所有原始产物只在本地控制面目录，API仅返回受限结果结构。检查点内的测试日志只保留头尾摘要，完整日志在artifacts中。

verified要求稳定复现、有效JUnit、原先失败与通过的测试均通过（无关用例允许显式skip并计入报告）、独立测试达到数量且无跳过。测试通过仍需人工审查源码。局限：无企业多租户身份体系、无任意仓库环境自动构建、无自动依赖/CI配置修复；真实模型、Docker和GitHub的外部集成需要在可用环境下继续验收；PostgreSQL与Redis已在本地容器实测，但不代表生产部署。

## 11. Redis 任务派发与进度通知（可选）

默认仍然是数据库轮询；设置 `REPOFIX_REDIS_URL` 后启用 Redis，只承担两件事：

- **任务派发（Streams）**：创建任务后 `XADD` run_id，worker 用 consumer group 阻塞 `XREADGROUP` 领取并 `XACK`；空闲超过租约的未确认消息用 `XAUTOCLAIM` 回收。
- **进度通知（Pub/Sub）**：每次节点检查点向 `repofix:events:{run_id}` 发布唤醒信号，SSE 收到后立即回读数据库事件，缩短页面延迟。

数据库仍然是唯一权威：任务状态、租约、节点检查点、事件游标都在 SQLite/PostgreSQL。Redis 消息丢失、重复或运行中不可用都不会丢任务：worker 每个循环仍回退到数据库 claim，SSE 回退到轮询；重复消息只会被租约 fencing 拒绝。Redis 不承担心跳、分布式锁、缓存或限流。

```powershell
python -m pip install -e ".[redis]"
docker compose up -d redis
```

```dotenv
REPOFIX_REDIS_URL=redis://127.0.0.1:6379/0
```

可选 `REPOFIX_QUEUE_STREAM`、`REPOFIX_QUEUE_GROUP`、`REPOFIX_EVENT_PREFIX` 修改默认名称；`python -m repofix.cli doctor` 会显示 broker 是否启用。

参考：[Trae Agent](https://github.com/bytedance/trae-agent)、[mini-SWE-agent](https://mini-swe-agent.com/latest/)、[GitHub Webhook验签](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)。本项目是独立实现，不是将参考仓库改名。


## 2026-11-25 集成验收更新

Docker与真实模型已进行后续验收，最新状态以[集成验收记录](docs/live-acceptance.md)为准，前文的首次交付状态保留作历史记录。
