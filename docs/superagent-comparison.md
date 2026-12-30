# 主流多 Agent 编排系统实战对照（2026-12-30 更新）

本文先给出 **2026 年底三套代表性落地路线**（`poteto/noodle` + `brainmaxxing`、OpenAI Symphony 模式、以及本仓库第八版 `reliable-agent-dispatch`）的客观对照，底部保留 2026 年 11 月初与 DeepSeek Super-agent 公开原型的历史对照记录。

---

## 一、`poteto/noodle` vs OpenAI Symphony vs `reliable-agent-dispatch`（第八版）

三者解决的其实是**不同工程重量级的问题**，不存在“谁替代谁”，而是各有极其鲜明的强项与边界：

| 维度 | [`poteto/noodle`](https://github.com/poteto/noodle) + `brainmaxxing` | OpenAI Symphony 模式 | `reliable-agent-dispatch`（第八版） |
| --- | --- | --- | --- |
| **核心定位** | 单仓轻量、Skill 驱动的极简 Agent 编排器（Go 单二进制 + 内嵌 Web UI） | 工单驱动、独立工作树、顶层编码会话自动执行器 | 面向真实商业桌面软件的多机异构生产工厂（开源积木拼装 + 业务硬门禁） |
| **状态与控制面架构** | **极度干净**：`internal/ingest`（统一接入去重）→ `internal/reducer`（纯函数状态归约）→ `internal/projection`（确定性投影 `orders.json`/`state.json`） | 围绕 Issue Tracker 状态驱动会话生命周期 | 4 状态文件账本 + Beads (Dolt) 单向 DAG 镜像；历史脚本演进较多，正准备向单一事件归约瘦身 |
| **调度机制** | **`Mise en Place` 两阶段**：确定性代码先生成单一快照 `.noodle/mise.json` → 调度 Skill 写提案 `orders-next.json` → 运行时校验后晋升 `orders.json` | 确定性守护程序拉取工单并调度顶层 Codex 会话，不养 AI 父对话 | 定时程序派单 + 推进员只在被点名阻塞时出场 + 难度路由器（`astra_router.py`） |
| **规则承载方式** | 规则下沉到各 `SKILL.md` 的 `schedule:` YAML frontmatter，无巨型总调度文档 | 按项目 `WORKFLOW.md` / 仓内规范驱动 | 常驻 `AGENTS.md` ≤8 KB 核心宪法 + 渐进式 Skill + 历史归档；硬红线全部下沉到脚本 |
| **外部任务源适配** | 极简 4 脚本 Adapter 协议（`sync`/`add`/`done`/`edit`，`stdin`/`stdout` + NDJSON） | 对接 Issue Tracker（Linear / GitHub Issues 等） | 客户反馈收件、用户专项、PR 审查跟进统一进同一本账 |
| **算力与执行环境** | 本地隔离 Git worktree（`tmux`）+ 可选云容器（Fly.io Sprites） | 隔离工作区 + 本地/远程执行节点 | **HashiCorp Nomad 实时异构集群**（云端 Spot Linux + Windows 物理机 + Mac 节点 + 主控机溢出）+ **Linux 多开 `Xvfb` 虚拟桌面池** + 真机 GUI 前台锁 |
| **CI / 合并与发版** | `auto` / `supervised` / `manual` 三档模式，串行合并回主干；侧重纯代码仓 + 命令行测试 | 面向 PR / CI 闭环 | **大改先合排序** + 同人分批合入（里程碑）+ **NAT 友好 ETag 0配额 GHA Ephemeral JIT Runner** + 独审顺手出定向 E2E 清单 + **每 3 小时确定性发版列车** |
| **知识沉淀与防腐化** | `brainmaxxing`：`brain/index.md` 轻索引 + `/reflect` 提炼 + **`/meditate` 定期修剪过时/冲突规则** + `/ruminate` 反刍历史日志 | 依赖代码仓内规范与 CI | **Shared-Core 代码棘轮**（只缩不增冻结旧架构）+ 摩擦账本 + 6 小时跨模块异构双盲深审 + 禁止凭记忆造轮子 |
| **唤醒与可观测性** | `fsnotify` + `control.ndjson` 事件驱动即时唤醒 + `go:embed` 内嵌 React 实时看板 | 服务日志与工单状态 | 2 分钟定时轮询 + `BOARD.md` + macOS 桌面宠物 + 居中硬卡点弹窗 |

### 一句话选型建议
- 如果你在维护**纯服务端/前端/开源库代码仓**，验证主要靠 `go test` / `cargo test` / `pytest`，强烈建议先用 **`poteto/noodle`** 或 **Symphony** 这类轻量干净的编排器，别一上来搭重型多机集群；
- 如果你在跑**真实商业桌面客户端 / 跨平台插件 / 多机异构编译与真机 GUI 验收 / 每日自动发版**，纯单机 worktree + 命令行单测撑不住真实生产现场，本仓库第八版的**开源积木拼装模式（Symphony + Nomad + Beads + GHA JIT + 大改先合 + 确定性发版列车）**会更贴近真实战场。

### 我们准备向 `poteto/noodle` 吸收的 3 个设计（控制面减脂）
我们在重工程实战上跑得很深，但也诚实看到一个副作用：自研调度目录一路长到了 280+ 个脚本与几十个分散的 `*-LATEST.json` 快照。对比 Noodle 后，以下三点最值得直接吸收：
1. **`Ingest → Pure Reducer → Projection`**：把分散的 `*-LATEST.json` 与 `BOARD.md` 收口成单一规范状态的纯投影，消灭大量事后对账脚本；
2. **`Mise` 单一备料快照 + 提案/校验分离**：把推进员需要读取的上下文压缩成一份只读 `mise.json`，AI 只写结构化提案，确定性代码验完硬红线再落盘执行；
3. **`/meditate` 定期规则与脚本修剪**：定期审计过时脚本、重复规则和互相打架的条文，把“给编排层减脂”做成常态机制。

---

## 二、历史对照：与 DeepSeek Super-agent 公开原型（2026 年 11 月第一版记录）

> 以下为本仓库 2026 年 11 月初第一版结构时的历史对照记录，保留作演进参照，不据此判断其他项目现有能力。

两套流程在持续负责人、独立执行、可靠交付和减少人工盯单方面相近；主调度职责和宿主程序保障不同。

| 方面 | 官方公开原型（2026-11 所读文档） | 本技能（第一版历史记录） |
| --- | --- | --- |
| 主调度 | Router 负责接单、路由与沟通，Worker 自行调查与实现；Router 提示词要求不添加实现方案 | 当时按任务设经理，主调度负责全局与用户沟通（第五版已改为脚本派单） |
| 执行归属 | 每个任务有独立会话与目录，后续讨论按订阅进入对应 Worker | 同题优先回原负责人，接手时恢复已有记录并核实际执行状态 |
| 持久交付 | 用数据库记录任务和待执行动作，通知与投递由宿主执行 | 规定先保存后通知、落实接续后确认 |
| 异步恢复 | 后台工作完成事件可唤醒 Worker | 要求识别实际启动与消息的区别；自动恢复能力须单独验证 |
| 多机与桌面 | 所读文档不能证明完整多机系统已实现 | 分开核算代理名额、机器资源、文件写权和桌面焦点 |
| 真实完成 | Worker 按其任务和工具验证结果 | 将源码、构建、所需平台操作、集成、发布和用户验收分别记录 |

### 参考来源
- [`poteto/noodle`](https://github.com/poteto/noodle) · [Noodle Docs](https://poteto.github.io/noodle/) · [`poteto/brainmaxxing`](https://github.com/poteto/brainmaxxing)
- DeepSeek Super-agent 公开原型：[README](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/main/README.md) · [000-philosophy](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/main/docs/000-philosophy.md) · [001-domain](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/main/docs/001-domain.md) · [003-execution](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/main/docs/003-execution.md) · [007-architecture](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/main/docs/007-architecture.md)
