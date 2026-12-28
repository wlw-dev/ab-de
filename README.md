# AB DE

AB Desktop Environment 是面向 Linux 掌机的原生 Wayland 桌面。上游 [niri](https://github.com/niri-wm/niri) 管理滚动平铺、动画和焦点环，[AB Core](https://github.com/wlw-dev/ab-core) 负责 Manuscript 目录与输入路由，启动器是按需运行的 GTK 3 Layer Shell 窗口。

[架构与平台边界](docs/architecture.md) · [开发约定](AGENTS.md)

![720 × 720 真机启动器](docs/launcher.png)

## 掌机 MVP

AB DE 只接收逻辑按键。Linux 64 位宿主可读取系统指定的 evdev 节点和键表，设备识别、面板、驱动及供电由系统维护。未提供手柄参数时仍能通过键盘或触摸操作启动器。

进入空工作区或关闭最后一个窗口时，启动器自动打开。按 B 或 Esc 可收起，重复的工作区通知不会再次打开它。手柄按 Menu 可随时重新打开。切回已有窗口的工作区时，启动器收起，焦点交给 niri 保留的窗口。

| 按键 | 实机行为 |
|---|---|
| Menu | 打开或收起启动器。打开时重新扫描应用目录 |
| LB / RB | 关闭浮层并向左 / 右聚焦一列 |
| LT | 按住查找 fn 层绑定，未定义时留空 |
| RT | 按住说话，松开后由豆包转写，DeepSeek 结合当前应用理解请求 |
| LT + RT | 按住 LT 再按 RT，松开 RT 后仅由豆包听写 |
| 方向键、A/B/X/Y、L3/R3 | 由当前应用的 Manuscript 决定。Start、Select 留空 |

启动器的 [独立 Manuscript](session/launcher.abm) 定义上、下、A 打开、B 取消。进入 Bash 后 A 和 B 均为空。文件管理器定义 A 打开、B 返回上级目录。

### 系统设置与语音

从启动器打开「系统设置」，也可以在会话内执行 `ab-de --settings`。方向键上下移动，A 操作，B 关闭。用键盘输入豆包语音和 DeepSeek 的 API Key，保存后下一次按 RT 即生效。已配置的值不回显，留空保留，勾选「移除」再保存可删除。配置文件位于 `$XDG_CONFIG_HOME/ab-de/voice.json`，默认 `~/.config/ab-de/voice.json`。这是用户私有的明文文件（0600），同一用户的其他进程仍可读取，不要分享或提交。可只配豆包用于听写。

- 需要 Python 3.11+、websockets 15+、PipeWire 的 pw-dump 和 pw-record，以及可用的默认录音输入。不会录制扬声器回放。没有麦克风、密钥或网络时仍可手动使用桌面。
- 按下 RT 时固定目标与模式，出现「正在听」后说话，30 秒内松开。录音中按 B 取消不会上传。松开后音频交给[豆包语音](https://docs.volcengine.com/docs/doubao-voice/unidirectional-streaming-automatic-speech-recognition-websocket?lang=zh)，普通 RT 还会把转写、当前公开上下文和提到的启动候选交给 [DeepSeek](https://api-docs.deepseek.com/)。两家服务可能计费，已发出的请求不能撤回。不要说出密钥或敏感内容。
- 助手可回答问题、提出打开已安装的应用、切换已公开的 Vim 模式或生成一行待输入文字。可说「打开系统监视器」。没有匹配的描述时仍能问答或请求打开应用。模型不会直接执行命令。
- 听写支持默认 Bash、Vim 插入模式与示例文本编辑器。两条路径都在浮层显示建议，A 确认、B 取消，不自动提交。切窗会取消待处理请求。文本编辑器使用 wtype，交付前请确认光标位置，GUI 内部光标变化无法由窗口管理器可靠识别。

### 文字助手试用

[原生 Local Agent](local-agent/README.md) 采用 Pi Rust，按请求启动。启用后，运行 `ab-de --ask` 输入单行问题，结合焦点应用的公开说明回答，或提议打开应用、切换 Vim 模式。A 确认，B 取消。文字入口和 RT 共享桌面授权逻辑，当前 RT 保留原有模型调用路径。未启用时无需运行助手进程。

### 在同一个 foot 窗口操作 Bash、Vim 和 htop

| 前台应用 | 默认逻辑按键 |
|---|---|
| Bash | 空输入行按 X 进入 Vim，Y 进入 htop。方向键保留命令行导航。已有输入时 X / Y 不提交也不清空它 |
| Vim 普通模式 | 方向键对应 h、j、k、l，A 进入插入。LT + B 请求关闭未修改的当前窗口 |
| Vim 插入模式 | B 回到普通模式。方向键不输入 hjkl。其他模式或状态未知时停用这些动作 |
| htop | 方向键导航。B 通过通用按键发送 F10，子进程退出后返回原终端 |

在 AB 的默认交互式 Bash 中也可用键盘运行 `vim` 和 `htop`。切换应用或焦点后，下一次按键和上下文查询自动使用新描述。无须网络或模型。已安装的 Bridge 会加载个人启动配置，仅在受管会话绑定 Readline F7。用户别名和函数保留。未握手的应用停用相关操作。

在带有本次 `NIRI_SOCKET` 的终端运行 `ab-de --context`，可以查看焦点应用的最小公开上下文。缺少匹配时返回 `null`。查询只读，不提供动作执行权限。不发送完整应用目录、执行参数或输入键表。

### 从 Manuscript 启动应用

参见 [Manuscript v2、在线安装与验证](docs/manuscript-v2.md) 和 [八份定义](session/manuscripts)。只有显式 launch 的应用显示在菜单中。终端和编辑器按声明获取 Bridge。系统监视器只需要底层软件。视频压缩器使用本地 GTK 自动表单与通用受控进程，需安装系统 ffmpeg、ffprobe。

只扫描受信任目录顶层的普通 .abm 文件。隐藏文件和软链接跳过，重复 ID 停用。旧版 AB_MANUSCRIPTS 目录在首次受管安装前仍可用。切换到受管版本时需一并选择希望保留的描述。普通扫描不会给插件或进程计划授权。

### 构建与运行

在同级目录检出 ab-core。需要 Rust 2024 工具链，目标机需有 niri、foot、wtype、Python 3.11+、OpenSSL 3、PyGObject、GTK 3 与 GtkLayerShell 0.1 的 GI 绑定，以及游戏手柄读取权限。示例依赖 Bash、htop、支持 +channel 与 Unix 套接字的 Vim、Thunar 和 Mousepad。

```sh
git clone https://github.com/wlw-dev/ab-core.git
git clone https://github.com/wlw-dev/ab-de.git
cd ab-de
cargo test --locked
cargo build --locked --release
python3 tests/launcher.py target/release/ab-de
python3 tests/evdev.py target/release/ab-de
python3 tests/workspaces.py target/release/ab-de
python3 tests/voice.py
base="$HOME/.local/share/ab-de"
apps="$HOME/.local/share/ab/manuscripts"
mkdir -p "$base/bin" "$apps"
install -m755 target/release/ab-de "$base/bin/"
install -m755 session/start "$base/"
install -m644 session/config.kdl session/launcher.py session/launcher.abm "$base/"
install -m644 session/providers.py session/settings.py session/voice.py session/local_agent.py "$base/"
# 随桌面安装文字助手。只构建手动宿主时可跳过以下两行。
cargo build --release --locked --manifest-path local-agent/Cargo.toml
install -m755 local-agent/target/release/ab-local-agent "$base/bin/"
install -m644 session/install.py session/ab_values.py session/capabilities.py session/process.py session/forms.py "$base/"
# 首次接入须由管理员提供可信源文件，当前仓库没有预设生产源。
"$base/bin/ab-de" --install --source "$HOME/ab-source.json" session/manuscripts/*.abm
niri validate -c "$base/config.kdl"
```

没有可信 Bridge 源时，可单独安装无需桥接的描述，例如 `"$base/bin/ab-de" --install session/manuscripts/20-monitor.abm`。升级会保留用户文件，新会话应用变更。旧版专用执行名需按示例迁移。

在本地活动文本终端运行 `~/.local/share/ab-de/start`。启动时若工作区已有窗口，直接保留当前工作。外接键盘可按 Mod+Shift+E 退出会话。退出会关闭当前会话的窗口，请先保存工作。默认启动目标不变。若自行编译 niri，可以把二进制放到 `$base/bin/`。掌机测试使用官方 v26.04 源码和锁定依赖，在 Debian 13 ARM64 构建容器运行 `cargo build --release --locked --no-default-features --bin niri`。

### 系统接入

由系统启动器在调用 `start` 前设置以下可选参数。需要板级显示兼容选项的设备请使用各自的系统入口，升级时先更新该入口。通用脚本不会探测机型或选择专用显示设置。

| 环境变量 | 含义 |
|---|---|
| `AB_LOCAL_AGENT` | 设为 1 启用文字试用入口。默认关闭，沿用系统设置中的 DeepSeek 密钥 |
| `AB_AGENT_MODEL` | 文字助手使用的 DeepSeek 模型名，默认 deepseek-flash |
| `AB_NIRI_CONFIG` | 完整 niri 配置的绝对路径。默认 `$AB_DE_HOME/config.kdl`。外部配置可用 include 引入通用布局和启动项 |
| `AB_INPUT_DEVICE` | 系统已选择、当前用户可读的 evdev 设备绝对路径 |
| `AB_INPUT_MAP` | UTF-8 格式键表的绝对路径，每行一个十进制 EV_KEY 键码和一个逻辑键，以空白分隔，支持 # 注释 |

后两个变量需成对提供。比如测试表可写成 `20 LB` 和 `21 RB` 两行，实际数值由硬件层提供。允许 MENU、LB、RB、LT、RT、UP、DOWN、LEFT、RIGHT、A、B、X、Y、L3、R3。未知键名、重复键码或空表会拒绝启动输入宿主。宿主只在启动时读表一次，随后阻塞读取按下和释放，忽略系统重复事件。换设备或改表后需重启宿主。设备断开时输入宿主退出，当前版本不支持自动热插拔重连。

`ab-de --stdin` 可直接接收每行一个逻辑键名，释放时加 `-` 前缀，便于测试。设备键表不进入 Manuscript 或 Agent 上下文。应用映射与全局路由仍分别由 Manuscript 和 AB Core 负责。

## 浏览器交互设计稿

以下内容演示后续产品设计，与当前实机功能分开。

![工作区交互设计](docs/preview.png)

[第二层与触屏轮盘](docs/layers.html) 演示同一个 Vim 动作怎样从不同入口调用。按住 W 模拟 LT，方向键模拟摇杆，松开 W 执行。W + A 保存，W + R 直接听写。触屏可点选或按住滑选。支持浏览器报告的标准映射手柄，未在真机验收。下表只描述工作区演示。

下载仓库或克隆到本地，直接在浏览器打开 [交互稿](docs/design.html)，滚到第三页。页面可以离线运行，无需安装依赖，不录音、不联网处理数据、不改动系统文件。

```sh
git clone https://github.com/wlw-dev/ab-de.git
cd ab-de
xdg-open docs/design.html
```

| 操作 | 键盘 | 效果 |
|---|---|---|
| LB / RB | ← / → | 移到相邻列。到边停住 |
| 方向键、A、B | ↑ ↓、A / Enter、B / Esc | 选项、确认、返回 |
| 演示按键表 | W | 查看当前应用动作，再按一次收起 |
| RT | R | 交给全局助手，由助手判断操作或听写 |
| 演示控制 | O / L | 全览 / 切换工作区，无手柄全局绑定 |

从默认查看器按 **R**，把正在看的图放进新稿。在编辑器按 **A** 手动改标题，再按 **R** 导出副本。文件管理器应选中新文件，再按 **B** 可撤销这次模拟导出。可以在全过程中切列查看源图和草稿。

下面是可选的个人绑定示例，掌机默认终端未加载该绑定。按 **→** 切到 foot，**W** 查看 Bash 按键，再按 **W** 收起。**A** 模拟运行 top，**W** 查看变化后的动作。按 **W** 收起，**B** 回到 Bash。终端容器始终相同。

## 应用描述与助手

AB Manuscript 独立于桌面宿主。每个应用用同一份声明描述动作、启用条件、手柄绑定和助手说明。个人覆盖可以新增启动命令、编辑器指令或应用动作。手柄路径只查本地动作表。普通 RT 的语音经转写后进入 Agent，LT + RT 则直接听写。对普通 RT 的请求，Agent 可以选择听写、请求动作、查找能力或澄清。

[开发联调说明](dev/README.md) 介绍豆包语音、DeepSeek 与独立 Manuscript 示例。浏览器演示与真实服务分离。

## 产品约定

- **工作区就是桌面。** 有窗口就回到工作，无窗口直接打开启动器。没有图标主页。
- **完全取消指针模式。** 依靠方向焦点、明确动作、快捷键与应用接口操作。无法操作的控件明确标出能力缺口，不模拟坐标点击。
- **助手全局可用。** 语音和文字表达同一个任务。结果在目标应用中可见、可改，手动修订优先。高风险操作必须明确授权。
- **原生 Wayland。** 采用上游 niri，不维护另一套窗口管理实现。普通 PC 与掌机共享交互逻辑。

[设计报告](docs/AB-DE.pdf) · [交互与跨应用设计](docs/interaction.md) · [原型验收清单](docs/checks.md)

## 参与与许可

欢迎提交具体操作序列、期望结果和实际落点。请使用虚构文件名及内容，避免附带私人屏幕、设备凭据或真实工作材料。

[MIT](LICENSE) 适用于本仓库内容。niri 是独立的上游项目，遵循其自身许可。
