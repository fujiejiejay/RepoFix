# 交付验证记录

日期：2026-11-24。Python 3.11.16，Windows；所有目标代码均为本项目自带可信样例。

## 已验证

- 48项pytest测试全部通过，14.95秒。包含真实子进程执行，未跳过。
- 分页、折扣、文本规范化三项Scripted回归均通过公开与独立测试。Scripted动作是测试fixture，不是模型准确率。
- 目标测试通过但破坏空列表行为的硬编码补丁，被独立测试拒绝。
- 保护路径、Git固定提交归档、CI文件保留、秘密文件排除、干净补丁重放、进程超时和取消。
- 模型接口401/403/429/500暂停；修复后续跑不重复基线；模型响应解析与usage处理使用MockTransport。
- 任务事件原子保存、租约竞争、过期worker fencing、取消与预算终态。
- API鉴权、任务输入、SSE游标、Webhook签名、同仓库事件范围与草稿PR幂等。GitHub使用MockTransport，没有创建真实PR。
- Ruff静态检查与Node JavaScript语法检查通过。
- 浏览器实际创建任务，通过SSE观察到verified；页面展示公开4项通过、独立5项通过。
- Wheel与源码包构建；Wheel包含全部图节点和静态页面资源。安装到独立临时目录验证CLI导入。

## 环境处理

受限沙箱内的Windows异步事件循环初始化停住；最终API/异步测试在获准的本地执行环境中完成。构建默认“先sdist再解包构建wheel”遇到Windows临时路径问题，改为分别构建wheel和sdist并验证产物。

## 待外部条件具备后验收

- 当前PATH未发现Docker CLI，WSL状态检查返回访问被拒绝；Docker容器路径只有命令构造单元测试，未执行真实容器。
- 未调用真实模型/搜索接口，没有模型修复准确率或真实供应商账单。
- 未连接真实GitHub、未发布PR、未启动PostgreSQL。SQLite路径已测试，PostgreSQL适配基于SQLAlchemy，需要真实数据库验收。
- 尚未建设跨仓库大规模独立评测集，当前3个样例只能用于分布内回归。

此记录不将已实现代码等同于外部集成或生产效果已验证。


## 2026-11-25 集成验收更新

Docker与真实模型已进行后续验收，最新状态以[集成验收记录](live-acceptance.md)为准，前文的首次交付状态保留作历史记录。

## 2026-11-26 PostgreSQL 验收

本地 PostgreSQL 17.12 容器（`docker compose up -d postgres`，127.0.0.1:6544）通过 SQLAlchemy + psycopg 3.3.9 接入。`REPOFIX_DATABASE_URL` 指向 PG 后：

- 三张表在 PG 中创建：`repofix_runs`、`repofix_events`、`repofix_deliveries`。
- `repofix.cli demo --backend local` 在 PG 上两次端到端运行，均为 verified（target/regression/独立测试全过），任务记录落库。
- 租约 claim、节点检查点与事件写入均走 PG；默认 SQLite 保留，用于零依赖的本地与 CI。
- 未做多 worker 并发压测；claim 的原子性由条件 UPDATE + PG 行锁保证，demo 已覆盖 claim 路径。
