# AB DE 原生 Local Agent 选型记录

**首版采用 [yannelli/pi-rust v0.13.40](https://github.com/yannelli/pi-rust/tree/24d5682013b56e4f4b0dcfaf7c3ebaad63fa46c2)。** [独立模块](../local-agent/README.md)固定 `pi-agent` 和 `pi-ai` 两个库，按需启动单次工作进程。[产品边界](product.md#ab-de-原生-local-agent)仍由 AB 决定。

## 文字试用版测量

Mac 上的 Debian 13 ARM64 容器，Rust 1.95，Linux musl release 二进制约 8.5 MiB。用本地 SSE 模拟模型、短 Vim 上下文和一次问答，预热一次后连续启动 15 个新进程，从启动到退出中位数 16.93 ms，最大 50.35 ms。另一次等待慢回复时，从 /proc 读取进程 RSS 为 6128 KiB。工作进程在返回提议后即退出，用户确认期间不驻留。

上述数字只计工作进程，未计 GTK、桌面、网络 TLS 或真实推理。容器中的进程耗时和内存不能当作掌机性能。下一步单独测量真机整条链路与空闲回收。

## 选型前的候选比较（历史记录）

| 方案 | 对 AB DE 有用的能力 | 选择时要核实的代价 |
|---|---|---|
| [官方 Pi Agent Core](https://github.com/earendil-works/pi/blob/main/packages/agent/README.md) + pi-ai | 自定义工具、流式事件、上下文变换、执行前拦截、单步动作提前结束。可由 AB 自行组织交互 | 官方实现采用 TypeScript，测试路径需要 Node 运行时。桌面应单独衡量其内存与分发成本。无需导入整个 Coding SDK |
| [yoagent](https://github.com/yologdev/yoagent) | Rust 库。可在模型请求和工具调用前后插入检查，支持运行中引导、预算、模拟模型和取消。适合让 AB 掌握工具与界面 | 先测最小工具集、取消传播、单步结束、供应商流式兼容与 ARM64 打包。没有可直接与本机 Pi 数据比较的 RSS 实测 |
| [yannelli/pi-rust](https://github.com/yannelli/pi-rust) | 社区 Rust 移植。仓库区分 pi-agent 核心循环与 pi-embedded 嵌入接口。有单会话性能报告 | 适合希望保留 Pi 行为的场景。核对所选接口能否完全关掉默认工具、扩展、自动加载和项目指令，确认嵌入 API 的版本稳定性 |
| [Rig 的 rig-agent](https://github.com/0xPlaygrounds/rig/blob/main/crates/rig-agent/README.md) | Rust，支持分步驱动、审批暂停和可序列化运行状态。适合必须跨中断恢复的长任务 | 需要明确检查点持久化和授权过期规则。先看桌面真实需求，再决定是否引入完整机制 |
| [Dicklesworthstone/pi_agent_rust](https://github.com/Dicklesworthstone/pi_agent_rust/blob/main/docs/sdk.md) | 另一个独立 Rust 移植，提供嵌入 SDK、工具注册与中止接口 | [许可证](https://github.com/Dicklesworthstone/pi_agent_rust/blob/main/LICENSE)含额外限制。本轮不选用或分发。不可因项目名称相似而套用另一移植的基准数据 |

[Pi 官方仓库](https://github.com/earendil-works/pi)与上述 Rust 移植分别维护。接入时要记录仓库、具体包、版本、构建选项和所用接口。只比较“Pi”和“Rust”容易混淆 CLI、SDK 以及两个不同 Rust 项目。

## 本机离线测量

环境为 macOS ARM64、Node 24.16.0、已安装的 `@earendil-works/pi-agent-core`、`pi-ai`、`pi-coding-agent` 0.85.1。每组使用全新 Node 进程，交替执行，首轮预热后各取 7 次。未联网、未读取用户模型密钥、未接入真实窗口或语音。框架只注册一个无副作用的模拟焦点查询工具。

| 进程到达的阶段 | 启动到就绪中位数 | 就绪时进程 RSS 中位数 |
|---|---:|---:|
| 空 Node 进程运行测试框架 | 27 ms | 41.0 MiB |
| 导入 Pi Agent Core 和 pi-ai，创建一个带工具的 Agent | 147 ms | 75.7 MiB |
| 仅导入完整 Pi Coding SDK 的入口，未创建会话 | 385 ms | 155.4 MiB |

计时由父进程在创建子进程前开始，读到第一条就绪消息时结束。RSS 取自 `process.memoryUsage.rss()`，包含 Node 和共享页。表中是使用已预热文件缓存的新进程启动，不是刚开机时的首次加载。三组就绪点不同，用来选择导入范围，不能当作相同功能的吞吐比较。

- 核心组在同一会话连续处理 50 次模拟请求。每次包含两条模拟模型回复和一次工具调用，共留下 200 条消息。结束时 RSS 中位数为 77.5 MiB。未包含真实模型提供方、长文档、语音与图形界面。
- 另一组 3 次独立样本中，50 轮结束后空闲 3 秒，进程 CPU 时间增量中位数约 0.47 ms，期末 RSS 中位数 60.7 MiB。这组启动中位数为 338 ms，说明本机负载和采样时段对启动耗时影响明显。短时空闲结果不能用于估算续航。
- 数值只反映当前 Mac 和本地包版本。Linux 掌机、带 TLS 的实际模型调用、带音频的交互和其他 Rust SDK 均未做同条件测量。

### 一项值得保留的操作优化

在同版本的 Pi Core 上，用模拟模型返回一个工具请求，并统计实际调用次数。默认流程请求模型两次、执行工具一次。工具成功后返回 `terminate: true`，只请求模型一次、执行工具一次。模拟焦点已变，用 `beforeToolCall` 拦截并结束，仅请求模型一次、执行工具零次。参见 [Pi 工具处理规则](https://github.com/earendil-works/pi/blob/main/packages/agent/README.md)。

这适合“保存当前文件”一类可由宿主确定结果的单步操作。宿主先验证目标和权限，确认应用确实完成动作后直接反馈。多步任务、结果未知或需要说明的失败仍需继续处理。插件钩子不能替代执行节点的最终校验。

## Rust 性能证据的适用范围

[yannelli/pi-rust 单会话基准](https://github.com/yannelli/pi-rust/blob/main/docs/benchmarks/README.md#single-session-startup)在 AWS Arm 服务器上对 Rust 0.13.38 和 Node Pi 1.12.0 各运行 20 次相同编程任务，使用录制的模型回复。下表为其作者报告的中位数。

| 测试条件 | Rust 到首次模型请求 | Node 到首次模型请求 | Rust 会话峰值 | Node 会话峰值 |
|---|---:|---:|---:|---:|
| 不加载扩展 | 25 ms | 259 ms | 27 MiB | 113 MiB |
| 加载报告所选的两个扩展 | 581 ms | 1,881 ms | 290 MiB | 440 MiB |

这是包含沙箱和工具的完整命令行会话，按 Linux cgroup 统计峰值。不能与上面的 macOS RSS 表做比值，也不能把 27 MiB 直接当作桌面常驻预算。扩展组合显著影响结果。首版只向助手提供当前任务所需的 AB 工具，避免为操作桌面启动完整编程环境。

## 在目标设备上如何决定

1. **固定工作负载。** 两个候选使用相同的焦点快照、Manuscript 公开动作、模型回放和进程边界。先做只读查询、保存、切窗后拒绝、取消、连续 50 轮、工作进程退出与恢复。每次记录请求数和工具执行数。取消后不得继续向新焦点交付旧动作。
2. **分开计时。** 在同一台 ARM64 Linux 设备交替运行两种实现。分开记录首次启动与预热后的进程就绪、RT 到首个可见反馈、转写完成到发出请求、模型首字、动作完成和取消耗时。报告中位数及 P95，注明样本量。使用用户配置的测试模型时，单列网络、语音和模型延迟。
3. **记录整机代价。** 比较纯手动、按需启动、预热常驻、空闲回收四种状态。测整个进程组 PSS、峰值内存、交换活动、空闲 CPU 与唤醒次数、安装体积、同场景电量消耗，以及手动切窗是否退化。记录硬件、版本、温度与供电条件。
4. **按结果选择。** 同等任务正确性和接管能力下，若 Rust 的内存、启动或续航优势足以抵消维护成本，优先 Rust。若两者都满足目标，选择更易维护的实现。低配设备可在按下 RT 时并行启动工作进程和采集语音，空闲后回收。任何情况下都保留原生助手与独立手动路径。

以上候选数据保留为选型背景。试用版依赖与实测范围见本文开头。
