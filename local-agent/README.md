# AB DE 原生 Local Agent · 文字试用版

本模块按请求运行 [yannelli/pi-rust v0.13.40](https://github.com/yannelli/pi-rust/tree/24d5682013b56e4f4b0dcfaf7c3ebaad63fa46c2) 的 `pi-agent` 与 `pi-ai`，在独立 Cargo 包中锁定提交和传递依赖。只注册 AB 提供的工具。没有编程 CLI、Shell 工具、插件加载或 Personal Agent 依赖。

## 试用

在 ab-de 根目录执行。前两条命令构建桌面和工作进程，第三条运行完全本地的集成测试，无需密钥。

```sh
cargo build --release --locked
cargo build --release --locked --manifest-path local-agent/Cargo.toml
python3 tests/local_agent.py target/release/ab-de local-agent/target/release/ab-local-agent
```

在 Linux 上按 [桌面安装步骤](../README.md#构建与运行) 同步更新宿主和会话文件。工作进程放在 `$AB_DE_HOME/bin/ab-local-agent`。在系统设置的「模型」页保存密钥并开启文字入口。默认模型为 `deepseek-flash`，`AB_AGENT_MODEL` 覆盖普通 RT 与 Pi 的模型名。未指定 `AB_LOCAL_AGENT` 时采用页面偏好，1 强制启用文字入口偏好，0 同时停用文字和创作。关闭本机助手同时停用普通 RT、文字与创作，独立听写仍可用。Pi 通过仅限 127.0.0.1、仅接收一次 POST 的随机端口提交请求，临时票据通过标准输入交付。真实密钥只由 Python 适配层使用，不跟随重定向。工作进程与宿主需要同步升级。

让 Vim 留在 AB 的前台，在同一用户、同一 `NIRI_SOCKET` 的另一个输入通道（如 SSH）运行下列命令。直接在焦点终端运行会改变该终端的前台进程。

```sh
ab-de --ask
```

输入一行「帮我进入插入模式」，回车。当前应用和模式允许时，桌面显示「应用操作 · 进入插入模式」。按 A 确认，按 B 或在请求端按 Ctrl+C 取消。再次运行命令可提出新请求。每次请求最多 4096 字节，不保留上轮对话。普通回答直接显示在请求端。动作回执「已交付」表示宿主已发送动作或启动进程，应用最终状态需另行核实。用户在操作交付后取消无法撤回已执行的操作。

## 信任边界

```mermaid
sequenceDiagram
    participant U as ab-de --ask
    participant H as 桌面宿主
    participant G as 确认浮层
    participant P as Pi Rust 进程
    participant M as 模型
    U->>H: 单行文字
    H->>H: 固定窗口、进程和当前应用状态
    H->>G: 请求和公开上下文
    G->>P: 过滤候选和当前可用工具
    P->>M: 全局提示、请求、动态数据
    M-->>P: 回答或单个工具调用
    P-->>G: 回答或提议，随后退出
    G-->>H: 展示待确认的动作
    H-->>U: 预览
    H->>H: 实体 A 确认后复核原目标、提议及权限
    H-->>U: 已交付或拒绝
```

- 会话的本地套接字权限为 0600。启用文字入口后，同用户进程可发起计费请求。请在可信会话中使用。请求端没有确认权限。桌面在等待期间仍处理手动接管、焦点变化和退出。断开连接或取消会终止等待中的工作进程，已发出的模型请求可能计费。
- [桌面适配器](../session/local_agent.py)通过子进程标准输入传入一次 JSON 和密钥。密钥只用于鉴权。工作进程不继承桌面套接字环境变量，不输出原始服务错误。进程隔离用于故障恢复，同用户进程仍有用户文件权限。
- 模型只收到用户输入、固定全局规则、当前应用公开说明、模式、可执行的公开动作和输入中提到的可用应用。动态说明作为数据发送。没有匹配的 Recipe 时仍可问答和提议打开应用。窗口标题、进程号、键表、执行参数和其他应用说明留在桌面。
- [创建应用](../docs/recipe-v2.md#一句话生成应用)独立使用 `draft`。只发送需求和匹配的公开签名，不附带焦点内容。宿主从本地批准的定义构造文件，助手没有安装或执行工具。
- 普通请求的 Pi 工具只提交 `open` 或 `action` 提议。应用操作取自宿主核验后的公开能力，现支持带状态回读的无参桥接按键。只允许一个工具调用，由桌面返回最终交付结果，省去第二次推理。模型输出不会被解释为终端输入。取消和失败均不自动重放。
- `AB_AGENT_TEST_PORT` 只供测试使用。设置时仅访问 127.0.0.1，跳过用户密钥读取。测试请求仍包含问题与动态说明，请仅用于隔离环境。

## 回归

```sh
(cd local-agent && cargo fmt --check && cargo test --locked && cargo clippy --locked --all-targets -- -D warnings)
# Linux，有真实 PTY、Vim、Bash 和 htop
python3 tests/terminal.py target/release/ab-de local-agent/target/release/ab-local-agent
# Linux，已有支持 Layer Shell 的 Wayland 会话
python3 tests/local_agent.py target/release/ab-de local-agent/target/release/ab-local-agent --gtk
```

测试使用本机 HTTP 回放和 niri 事件替身。首条集成命令用替身反馈预览，`--gtk` 使用正式浮层。终端测试通过真实 Vim 通道读取模式，覆盖启动延迟、查询超时后隐藏动作与重连、确认前人工改变模式、越权退出被拒绝和插入模式往返。用例会主动让 Vim 忙于脚本 400 毫秒，出现模式超时日志符合预期。
