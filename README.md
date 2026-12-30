# Reliable Agent Dispatch

[English](README.en.md)

**一个人带几十个 AI 代理做真实产品开发时，我们摸索出来的调度方式，以及交过的学费。**

我们在 APlus（SketchUp 柜体设计插件与独立桌面 App 双端产品）的开发中，让 30–50 个 AI 代理分工改代码、编译，并在 Mac、Windows 与 Linux Xvfb 虚拟桌面里实机验证，几乎每天多版自动化发布。

> **2026-12-30 第八版：不再从零造轮子——用开源积木拼装生产级 AI 工厂。** 这一版新增 [第八版：用开源积木拼装生产级 AI 工厂](docs/composable-open-source-factory.md)（OpenAI Symphony + HashiCorp Nomad + Beads + GHA 自托管 Ephemeral JIT + **`tree-sitter` 函数级原子锁 / `mergiraf` 函数级语义合并** + `cargo-nextest`/`sccache`/`paths-filter` + Linux `Xvfb` 虚拟桌面池，以及同人分批合入 + 大改先合 + 独审轮次衰减与长尾留档 + 确定性发版列车 + 代码棘轮），同步放出零依赖可运行开源模块 [reference/COMPOSABLE-STACK.md](reference/COMPOSABLE-STACK.md)（`nomad_gha_jit_dispatcher.py`、`merge_ordering.py` 与 `setup_mergiraf.sh`），并更新 [与 `poteto/noodle` / OpenAI Symphony 的一线实战对照](docs/superagent-comparison.md)。

```mermaid
flowchart LR
    U[用户] <--> A[顾问<br/>讨论、登记条目]
    A --> Q[(反馈账<br/>四个状态)]
    T[派单脚本<br/>每 2 分钟 · 不经 AI] <--> Q
    T -->|开会话 / 叫醒 / 归档| W1[执行者：问题 1<br/>定位到验收]
    T --> W2[执行者：问题 2]
    T --> W3[执行者：问题 3]
    T -->|阻塞判断单| P[推进员<br/>只在被点名时出场]
    P -->|带新办法叫醒| W1
    T -->|只限硬卡点| B[居中提醒框] --> U
    W1 & W2 & W3 -.按需调用.-> M[分配脚本<br/>按实时压力]
    H[自愈手册 · 本机看门狗] -.兜底.-> M
```

## 五条核心

1. **一个独立问题交给一个顶层会话，从定位做到验收。** 不按阶段换人，不按机器拆；做完归档。
2. **派单交给程序，判断才交给 AI。** 开会话、叫醒、归档、对账由定时程序做；推进员只在脚本点名时出场，判断完自己叫醒原执行者。
3. **限制性规矩要能指到用户原话，误拦一次就拆。** 新增门槛要用户批准；拦过正常情况的检查删掉或降成只记录。
4. **能写成脚本的写成脚本，账要对上实物。** “已发”看代码，“已唤回”看实际开工；机器按实时压力放行，出了事由机器自己兜底。
5. **只在硬卡点打扰人。** 普通取舍按推荐直接办；硬审批和缺材料用不会自动消失的提醒；进展留在账本里，想看时问顾问。

## 仓库里有什么

| 文件 | 内容 |
| --- | --- |
| [第八版：用开源积木拼装生产级 AI 工厂](docs/composable-open-source-factory.md) | **第八版新增**：Symphony + Nomad + Beads + GHA Ephemeral JIT + CI 三件套 + 大改先合 + 独审出定向 E2E + 确定性发版列车 + 代码棘轮 + 云成本避坑 |
| [开源拼装参考实现（Nomad GHA JIT & 大改先合）](reference/COMPOSABLE-STACK.md) | **第八版新增**：零依赖 `nomad_gha_jit_dispatcher.py`（ETag 304 零配额轮询穿透 NAT）、`merge_ordering.py` 与完整单测 |
| [主流多 Agent 编排实战对照（含 `poteto/noodle` / Symphony）](docs/superagent-comparison.md) | **第八版更新**：`poteto/noodle`（+ `brainmaxxing`）vs OpenAI Symphony vs `reliable-agent-dispatch` 深度对比与控制面减脂计划 |
| [Astra 6.3 太强却不够用？如何用最少的 token 干最高的效益](docs/maximize-astra.md) | 第七版：46,869 轮实测、三段式难度打分与动态升级、7 重反混杂归因、快慢双环 Process RSI |
| [Astra 难度路由器与慢环巡检](reference/ASTRA-ROUTER.md) | 第七版：零依赖开源 `astra_router.py`、`router_rules.example.json`、`astra_patrol.example.py` 与完整单测 |
| [参考实现](reference/README.md) | 第六版起：两分钟推进脚本、账本、哨兵与自愈、桌面宠物的可运行骨架 |
| [瓶颈去了发版](docs/release-bottleneck.md) | 第六版新增：常青主干与冲突回派、半拉子迁移、粗粒度锁、哨兵与自愈 |
| [近 7000 亿 token 实战](docs/token-factory.md) | 第六版新增：代码工厂整体怎么转、反馈分流、模型分工、云端编译 |
| [调度员换成脚本：多代理调度第五版](docs/dispatcher-is-a-script.md) | 第五版新增：派单交给程序、执行者改顶层会话、拆角色先列隐性职责、只在硬卡点打扰人 |
| [账本要对上实物：多代理调度第四版](docs/ledger-meets-reality.md) | 账本对上实物、误拦一次就拆、一版一人做到底 |
| [规矩写成脚本，机器自己兜底](docs/scripts-and-self-heal.md) | 规矩写成脚本、机器分配、自愈 |
| [调度技能](skills/reliable-agent-dispatch/SKILL.md) | 给 AI 助手读的技能本体 |
| [脚本合同](skills/reliable-agent-dispatch/references/scripts.md) | 状态机、派单、卡死报告、机器分配、自愈、看门狗该满足什么 |
| [核心速读](QUICKSTART.md) | 五分钟看懂骨架 |
| [经理是公共设施（第二版）](docs/coordination-structure.md) | 一个问题一个线程做到底；短上下文交接的学费 |
| [演进文章](docs/workflow-evolution.md) | 这套结构一步步试出来的过程，失败和修正都保留了 |
| [多经理调度架构（第一版，历史）](docs/manager-architecture.md) | 11-05 的版本，部分规则已被后两版推翻 |
| [规则与成熟概念对照](docs/concept-map.md) | 每条规则在分布式系统和工程管理里对应什么 |

## 怎么用

让支持技能的助手读取 [SKILL.md](skills/reliable-agent-dispatch/SKILL.md)。单个小问题直接做完就行。有多个互不依赖的问题时，一个问题开一个执行者；再按 [脚本合同](skills/reliable-agent-dispatch/references/scripts.md) 把状态、派单和机器分配做成脚本。先核你的宿主能不能由程序直接开会话和叫醒执行者，见 [宿主适配](skills/reliable-agent-dispatch/references/host-adaptation.md)。

这是一套技能和经验，加一份能跑的参考实现（[reference/](reference/README.md)），不是完整的执行框架。发版、合并队列、机器分配和线程恢复，要按你自己的工具链去接。**我们的条件是 51.2 万上下文、约 98% 缓存命中、单个任务几小时、四台机器（其中两台 Windows 也是用户自己在用的电脑）。** 你的条件不一样的话，请先读第二版主文第一节，再决定照搬哪些。

## 数字的口径

所有数字都来自我们本机的会话和资源记录，按线程去重、按北京时间分日统计。都是实际观察，不是受控基准，同期还有别的干扰。

## 历史版本

> **2026-12-12 第七版：用最少的 token 干最高的效益。** 新增 [Astra 6.3 太强却不够用？如何用最少的 token 干最高的效益](docs/maximize-astra.md) 实战长文与零依赖开源模块 [astra_router.py](reference/ASTRA-ROUTER.md)（三段式 0–100 难度打分 + 运行时动态自升级 + 7 重反混杂归因统计 + 快环额度熔断 + 慢环每小时只读异构巡检模板），46,869 轮实测仅花 ~11% 总额度即可把最难主线一击通过率拉到 99.0%、返工率压至 1/3。

> **2026-12-01 第六版：拿去就能跑。** 补了两篇实战长文（[近 7000 亿 token 实战](docs/token-factory.md)、[瓶颈去了发版](docs/release-bottleneck.md)），并第一次放出可运行的参考实现 [reference/](reference/README.md)（两分钟推进脚本、账本、哨兵与自愈、桌面宠物）。

> **2026-11-24 第五版。** 前四版的中心一直是一个 AI 对话（主调度），每 5 分钟醒一次，跑脚本、读结果、把开工单转给执行者。查下来它 215 次调用一次都没读报红全文；它存在的唯一原因，是子代理只有父对话能叫醒。现在执行者改成顶层会话，派单交给每 2 分钟跑一次的普通程序；要判断的才叫推进员；用户找顾问登记条目；只在硬卡点弹提醒。详见 **[调度员换成脚本：多代理调度第五版](docs/dispatcher-is-a-script.md)**。

> **2026-11-20 第四版。** 第三版把规矩写成了脚本。之后三天又冒出三个问题：统计在说谎（41 条“待发版”里 27 条早就发了）；门槛从文字搬进代码，拦的全是正常情况；发版改成流水线后，每版 token 反而是手工发版的四倍。现在的做法：账本对上实物（代码、进程、会话），不对登记；误拦一次就拆；脚本替代代理，而不是让代理盯着脚本；巡检升级为推进员；用户每小时看一页人话近况。详见 **[账本要对上实物：多代理调度第四版](docs/ledger-meets-reality.md)**。

> **2026-11-17 第三版。** 第二版把经理改成了公共设施。之后的五天，目标变成“用户去睡觉，系统自己连续跑”。这期间发现，拖慢我们的大多是自己加的规矩：一天多 3383 条消息里，测试账号轮流用、授权链、额外审查这几类代理自加的门槛，比真实产品缺陷还多。现在的做法是：限制性规矩要能指到用户原话；能写成脚本的写成脚本；机器按实时压力分配；出了事由自愈手册和本机看门狗兜底。详见 **[规矩写成脚本，机器自己兜底：多代理调度第三版](docs/scripts-and-self-heal.md)**。

## 许可

本仓库原创技能与说明采用 [MIT 许可](LICENSE)。本仓库与 DeepSeek、Anthropic、OpenAI 均无官方关联，产品名只用于说明使用背景。
