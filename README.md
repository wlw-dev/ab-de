# AB DE

AB Desktop Environment 是可独立安装的 Linux 原生 Wayland 桌面环境，当前优先在掌机上验证。上游 [niri](https://github.com/niri-wm/niri) 管理滚动平铺、动画和焦点环，[AB Core](https://github.com/wlw-dev/ab-core) 负责 Recipe 目录与输入路由，启动器是按需运行的 GTK 3 Layer Shell 窗口。

[五仓整合计划与桌面任务](docs/integration.md) · [架构与平台边界](docs/architecture.md) · [开发约定](AGENTS.md)

下一里程碑　[五分钟真机演示计划](docs/demo-5min.md) · [界面设计与主题](DESIGN.md) · [桌面动效与验收](docs/visual.md) · [早期系统设置交互稿](docs/settings.html)

打开「系统设置 → 桌面」，点选「日晒」「暮色」「夜航」或「云岚」即保存。受管会话同步更新工作区、窗口圆角、焦点与 AB 界面。新开的 foot 终端采用主题读数色。自定义皮肤可单独更换配色或造型，见[暖阳示例](DESIGN.md#添加本地主题)。

![720 × 720 真机启动器](docs/launcher.png)

## 登录与原生应用

发行版可以通过 [install-session](install-session) 将桌面、原生 Local Agent 和独立的 Wayland 会话文件装入打包暂存树。支持已有的用户目录和文本终端启动方式。安装、回退、组件版本与验证边界见[Linux 应用目录与联合验收](docs/native.md)。没有默认开启远程服务。

- Mod + Space 或 Menu 打开应用。系统和用户的可见 Desktop Entry 与 Recipe、虚拟应用、我的应用共用一个列表。普通应用不需要描述、Bridge、手柄、模型或服务器。按 Home / End 可到首尾。
- 直接点应用、按 Enter 或 A 打开。同名项先核对来源。带省略号的行可点右侧按钮，或按 F10、键盘菜单键、手柄 X 查看系统公开的快捷动作。选中后再核对，Esc 或 B 返回。LT 和标题栏「动作」仍查看当前窗口的 Recipe 动作。
- 「获取软件」列出可用系统渠道。先核对入口，再在软件中心选择目标、来源、权限并确认或取消。没有软件中心时按提示使用发行版工具或 Flatpak。列表会在打开时和系统目录变化后重新查询，入口被替换或移除时请重新选择。

## 掌机 MVP

AB DE 只接收逻辑按键。Linux 64 位宿主可读取系统指定的 evdev 节点和键表，设备识别、面板、驱动及供电由系统维护。未提供手柄参数时仍能通过键盘或触摸操作启动器。

进入空工作区或关闭最后一个窗口时，启动器自动打开。按 B 或 Esc 可收起，重复的工作区通知不会再次打开它。手柄按 Menu 可随时重新打开。切回已有窗口的工作区时，启动器收起，焦点交给 niri 保留的窗口。

| 按键 | 默认行为 |
|---|---|
| Menu | 打开或收起启动器。打开时重新扫描应用目录 |
| LB / RB | 关闭浮层并向左 / 右聚焦一列 |
| LT | 单点打开或收起当前应用动作。按住配合其他键使用 fn 层，松开后不会再打开面板 |
| LT + B | 按住左扳机再按 B 请求关闭当前窗口。浮层打开时只返回浮层上一级 |
| RT | 按住说话，收到终稿后由配置的模型结合当前应用理解请求 |
| LT + RT | 按住 LT 再按 RT，松开 RT 后预览文字，不调用规划模型 |
| 方向键、A/B/X/Y、L3/R3 | 由当前应用的 Recipe 决定。Start、Select 留空 |

启动器的 [独立 Recipe](session/launcher.abr) 定义上、下、A 打开、B 取消和 X 查看桌面快捷动作。进入 Bash 后 A 和 B 均为空。文件管理器定义 A 打开、B 返回上级目录。

### 纯手柄写作

[当前应用动作](docs/writing-actions.png) · [手柄键盘](docs/writing-keyboard.png)（Linux ARM64 虚拟机截图）

打开 **Vim**。使用已审核的 [Vim 描述修订 5](session/recipes/50-vim.abr) 和 Bridge 1.0.3，无需网络、模型、麦克风或外接键盘。已有安装需更新桌面和会话文件，从可信签名源升级对应组件，重新进入桌面。详见[安装与维护](docs/recipe-v2.md#安装与维护)。

1. 新窗口按 A 进入插入模式。单点 LT，选「手柄键盘」，按 A。方向键选字母组，再按 A 选字符。右下键依次切换拼音、大写、小写。拼音按单字输入，ü 用 v，拼完后选「选字」，候选较多时点「下页」。支持 GB 2312 一级字和部分多音字，无联想。
2. X 退格，B 返回上一级，Y 把预览写到光标处。每次最多 512 字，不能只交付空白。退出整个面板会放弃未写入内容。插入模式下 LT + → 换行，LT + ← 退格。也可用原有的 LT + RT 听写。
3. B 回普通模式。LT + X 撤销上次编辑，LT + A 从行尾续写。Y 保存为新文稿，或单点 LT 选「保存为新文稿」。每次按保存都会在 `~/Documents/AB/` 新建带时间和序号的 Markdown 文件，已有文件保留。检查 Vim 底部反馈。
4. 保存后按 LT + B 关闭。重新打开 Vim，在空白、未修改的窗口按 X 打开文件名时间最新的文稿。也可用文件管理器查看之前的版本。

**当前应用动作**也可从启动器标题栏「动作」、Mod + P 或 `ab-de --actions` 打开。方向键选择，A 执行，B 返回。触屏直接点选。键盘用方向键、Enter、Esc，手柄键盘里用 Backspace 退格、Tab 切换中英文、Ctrl + Enter 写入。动作按当前绑定、应用状态和宿主能力过滤。面板打开后切换窗口会取消。缺少应用描述或桥接时不猜测按键。普通 GUI 只能核对窗口，无法确认内部光标。

### 关闭当前窗口

按住 LT（L2）再按 B。普通窗口保留应用自己的保存提示。受管 Vim 在普通和插入模式都能使用，有改动时默认「继续编辑」，按 B 也可取消。按 ↓ 再按 A 选择「保存为新文稿并关闭」，保存失败会保留窗口。从 Bash 打开的 Vim 退出后回到 Bash。其他受管终端会先询问是否结束会话。

### 界面语言

默认简体中文。在 **系统设置 → 桌面 → 语言** 点按或按 A 切为 English，在 **Settings → Desktop → Language** 可切回简体中文。设置窗口立即更新，其他已打开的 AB 窗口下次打开时生效。选择写入 `$XDG_CONFIG_HOME/ab-de/language`（默认 `~/.config/ab-de/language`），缺失或无效时使用中文。

日晒和暮色的英文界面使用随桌面安装的 [Space Grotesk](session/fonts/OFL.txt)。字体只在 AB 窗口进程中加载。字体文件缺失或 Pango 不支持加载时沿用主题原字体。中文和终端字体保持不变。

手柄键盘仍可使用拼音和英文，文稿、文件名、动作 ID、应用授权和主机 locale 不变。第三方应用、用户制作的应用名称、模型返回内容和语音识别语言由各自来源决定。新增界面使用 `language.tr` 翻译静态文案，英文收录在 `session/english.py`，先翻译模板再填入用户数据。

### 关于本机

在 **系统设置 → 关于本机** 或 **Settings → About** 查看设备型号、AB DE 版本、操作系统、内核、处理器、当前显示器的逻辑尺寸、电池电量和开机时长。内存取系统可用内存，存储取主目录所在文件系统。两条读数和进度条都表示可用量占总量的比例。

进入页面时在本机读取一次。方向键上下滚动，A 或 Enter 刷新，B 或 Esc 返回。也可点按刷新或滑动查看。没有电池的设备不显示电量，系统未提供的读数会省略或标为未知。无需联网或管理员权限。

### 系统设置与语音

从启动器打开「系统设置」，也可以在会话内执行 `ab-de --settings`。宽屏双栏，窄屏先选分类。方向键上下移动，A 或 Enter 进入和操作，B 或 Esc 逐级返回。编辑未保存的内容时可选择继续或放弃。输入密钥需要键盘，已有密钥不回显，留空保留，移除需再次确认。配置文件位于 `$XDG_CONFIG_HOME/ab-de/voice.json`，默认 `~/.config/ab-de/voice.json`。这是用户私有的明文文件（0600），同一用户的其他进程仍可读取，不要分享或提交。可只配豆包用于听写。

- **桌面**　开关原生动画，或缩短切列并关闭开合动效。默认列宽有 84%、88%、94% 三档，影响新列。预览会切到真实邻窗后返回。受管会话校验并加载配置，通过后保存到同目录 `desktop.json`。自管入口未接入时只读。
- **模型**　本机助手、文字入口、应用创作可分别设置。兼容接口填写 HTTPS 根地址，如 `https://example.invalid/v1`，系统追加 `/chat/completions`。更换地址会要求确认并解除旧密钥绑定。普通 RT 与 Pi 共用模型配置。兼容服务用于 Pi 时还需支持 SSE 和工具调用。
- **语音**　独立听写开关、默认输入检测、5 秒本地电平检查、豆包接口及资源 ID。默认松开后上传，可显式开启[豆包实时识别](https://docs.volcengine.com/docs/doubao-voice/bidirectional-streaming-automatic-speech-recognition-websocket?lang=zh)。可选离线识别需安装 vosk 并将解压后的 [vosk-model-small-cn-0.22](https://alphacephei.com/vosk/models) 目录放入 `$AB_DE_HOME`。仅点击并确认测试才向服务发送固定短消息或半秒静音，可能计费。连接测试不能保证真实语音识别或工具调用成功。
- **网络**　通过 iproute2 读取默认路由。可选的 NetworkManager 和 nmcli 提供 Wi-Fi 开关、连接状态与已保存网络重连。权限不足或不支持时明确说明，不调用 sudo。
- 需要 Python 3.11+、websockets 15+、PipeWire 的 pw-dump 和 pw-record，以及可用的默认录音输入。不会录制扬声器回放。没有麦克风、密钥或网络时仍可手动使用桌面。
- 按下 RT 时固定目标与模式，出现「正在听」后说话，30 秒内松开。离线模式在本机识别，豆包实时模式边说边上传，松开后上传模式在录音中按 B 取消不会上传。实时字幕仅供预览，收到终稿再确认。可点箭头移到屏幕另一侧，长文可滚读。普通 RT 还会把转写、当前公开上下文和提到的启动候选交给 [DeepSeek](https://api-docs.deepseek.com/)。两家服务可能计费，已发出的请求不能撤回。不要说出密钥或敏感内容。
- 助手可回答问题、提出打开已安装的应用、切换已公开的 Vim 模式或生成一行待输入文字。可说「打开系统监视器」。没有匹配的描述时仍能问答或请求打开应用。模型不会直接执行命令。
- 听写支持默认 Bash、Vim 插入模式与示例文本编辑器。两条路径都在浮层显示建议，A 确认、B 取消，不自动提交。切窗会取消待处理请求。文本编辑器使用 wtype，交付前请确认光标位置，GUI 内部光标变化无法由窗口管理器可靠识别。

### 文字助手试用

[原生 Local Agent](local-agent/README.md) 采用 Pi Rust，按请求启动。启用后，运行 `ab-de --ask` 输入单行问题，结合焦点应用的公开说明回答，或提议打开应用、切换 Vim 模式。A 确认，B 取消。文字入口和 RT 共享桌面授权逻辑。工作进程仅在需要时启动。

### 说一句话创建应用

安装并审核[转码](session/recipes/70-ffmpeg.abr)与[复制](session/recipes/75-copy.abr)两项能力后，在启动器按住 RT 说「帮我做一个视频压缩后自动备份的小应用，压缩文件和备份都给我」。也可以通过已启用的 `ab-de --ask` 输入这句话。核对预览，按 A 安装并打开，B 取消。选择视频、画质并再次确认。已安装的应用可从 Menu 反复打开，不再需要模型。详见[安装条件、权限和结果](docs/recipe-v2.md#一句话生成应用)。

不配置模型也可以创建应用。打开启动器里的「新建应用」，按顺序点选动作，点画质或副本类型切换选项。名称留空会自动命名。先核对安装预览，安装后再选文件。已生成的入口带「我的应用」标记。完成后按两次 B 或 Esc 回到启动器，自动定位刚才使用的应用。

已安装工作进程、启用本机助手和应用创作且没有模型密钥时，语音和文字创作只在本机按动作名称和选项的出现顺序匹配。适合「做个压缩视频再备份的工具」等明确请求。请在安装前核对每一步。未匹配到动作或顺序不兼容时，可以从「新建应用」手动调整。已配置模型时由 Pi 提议，不会在服务出错后擅自切换处理方式。

### 在同一个 foot 窗口操作 Bash、Vim 和 htop

| 前台应用 | 默认逻辑按键 |
|---|---|
| Bash | 空输入行按 X 进入 Vim，Y 进入 htop。方向键保留命令行导航。已有输入时 X / Y 不提交也不清空它 |
| Vim 普通模式 | 方向键对应 h、j、k、l，A 进入插入。LT + B 请求关闭，未保存时先确认 |
| Vim 插入模式 | B 回到普通模式。方向键不输入 hjkl。其他模式或状态未知时停用这些动作 |
| htop | 方向键导航。B 通过通用按键发送 F10，子进程退出后返回原终端 |

在 AB 的默认交互式 Bash 中也可用键盘运行 `vim` 和 `htop`。切换应用或焦点后，下一次按键和上下文查询自动使用新描述。无须网络或模型。已安装的 Bridge 会加载个人启动配置，仅在受管会话绑定 Readline F7。用户别名和函数保留。未握手的应用停用相关操作。

在带有本次 `NIRI_SOCKET` 的终端运行 `ab-de --context`，可以查看焦点应用的最小公开上下文。缺少匹配时返回 `null`。查询只读，不提供动作执行权限。不发送完整应用目录、执行参数或输入键表。

### 从 Recipe 启动应用

参见 [Recipe v2、在线安装与验证](docs/recipe-v2.md) 和 [九份定义](session/recipes)。只有显式 launch 的 Recipe 提供独立启动项。无启动项的 GUI 描述仍可用于增强匹配窗口。终端和编辑器按声明获取 Bridge。系统监视器只需要底层软件。视频压缩器使用本地 GTK 自动表单与通用受控进程，需安装系统 ffmpeg、ffprobe。

只扫描受信任目录顶层的普通 .abr 文件。隐藏文件和软链接跳过，重复 ID 停用。首次受管安装前可通过 `AB_RECIPES` 指定目录，默认使用 `~/.local/share/ab/recipes`。切换到受管版本时需一并选择希望保留的描述。普通扫描不会给插件或进程计划授权。

### 构建与运行

在同级目录检出 ab-core。需要 Rust 2024 工具链，目标机需有 niri、foot、wtype、Python 3.11+、OpenSSL 3、PyGObject、GTK 3 与 GtkLayerShell 0.1 的 GI 绑定，以及游戏手柄读取权限。示例依赖 Bash、htop、支持 +channel 与 Unix 套接字的 Vim、Thunar 和 Mousepad。

```sh
git clone https://github.com/wlw-dev/ab-core.git
git clone https://github.com/wlw-dev/ab-de.git
cd ab-de
cargo test --locked
cargo build --locked --release
python3 tests/launcher.py target/release/ab-de
python3 tests/test_motion.py
python3 tests/test_services.py
python3 tests/evdev.py target/release/ab-de
python3 tests/workspaces.py target/release/ab-de
python3 tests/voice.py
base="$HOME/.local/share/ab-de"
apps="$HOME/.local/share/ab/recipes"
mkdir -p "$base/bin" "$base/fonts" "$apps"
install -m644 session/fonts/SpaceGrotesk.ttf session/fonts/OFL.txt "$base/fonts/"
install -m755 target/release/ab-de "$base/bin/"
install -m755 session/start "$base/"
install -m644 session/config.kdl session/*.py session/launcher.abr "$base/"
# 随桌面安装文字助手。只构建手动宿主时可跳过以下两行。
cargo build --release --locked --manifest-path local-agent/Cargo.toml
install -m755 local-agent/target/release/ab-local-agent "$base/bin/"
# 首次接入须由管理员提供可信源文件，当前仓库没有预设生产源。
"$base/bin/ab-de" --install --source "$HOME/ab-source.json" session/recipes/*.abr
niri validate -c "$base/config.kdl"
```

没有可信 Bridge 源时，可单独安装无需桥接的描述，例如 `"$base/bin/ab-de" --install session/recipes/20-monitor.abr`。升级会保留用户文件，新会话应用变更。旧版专用执行名需按示例迁移。

在本地活动文本终端运行 `~/.local/share/ab-de/start`。启动时若工作区已有窗口，直接保留当前工作。外接键盘可按 Mod+Space 唤起应用，Mod+左右方向键切列，Mod+R 切换列宽，Mod+P 当前应用动作，Mod+O 全览，Mod+Q 关闭当前窗口。Mod+Shift+E 退出会话。退出会关闭当前会话的窗口，请先保存工作。默认启动目标不变。若自行编译 niri，可以把二进制放到 `$base/bin/`。掌机测试使用官方 v26.04 源码和锁定依赖，在 Debian 13 ARM64 构建容器运行 `cargo build --release --locked --no-default-features --bin niri`。

### 在 Mac 体验

已部署的隔离虚拟机可用 [AB-DE.command](dev/orbstack/AB-DE.command) 进入。详见 [OrbStack 运行与验证记录](dev/orbstack/README.md)。该入口只用于开发体验，常规安装无需 OrbStack 或远程显示服务。

### 系统接入

由系统启动器在调用 `start` 前设置以下可选参数。需要板级显示兼容选项的设备请使用各自的系统入口，升级时先更新该入口。通用脚本不会探测机型或选择专用显示设置。

| 环境变量 | 含义 |
|---|---|
| `AB_DE_DATA` | 系统安装下用户的受管版本与创作数据目录。旧用户安装默认沿用 AB_DE_HOME |
| `AB_LOCAL_AGENT` | 未设置时采用用户偏好，文字入口默认关、创作默认开。1 强制启用文字入口偏好，0 强制关闭文字和创作。仍受本机助手总开关限制，独立听写单独控制 |
| `AB_AGENT_MODEL` | 覆盖普通 RT 与 Pi 的模型名，默认 deepseek-flash，接口地址和密钥仍取自系统设置 |
| `AB_NIRI_CONFIG` | 完整 niri 配置的绝对路径。默认 `$AB_DE_HOME/config.kdl`。外部配置可用 include 引入通用布局和启动项 |
| `AB_MOTION_DIR` | 受管会话的用户私有运行目录。默认入口自动创建。外部入口需显式提供并保留相对 include 依赖，启动脚本将完整入口链接为 base.kdl，按偏好生成有限档位并记录生效状态 |
| `AB_DISABLE_ANIMATIONS` | 设为 1 时受管入口强制关闭 niri 与 GTK 动效，保留用户偏好。完全自管入口需自行关闭 niri 动画 |
| `AB_INPUT_DEVICE` | 系统已选择、当前用户可读的 evdev 设备绝对路径 |
| `AB_INPUT_MAP` | UTF-8 格式键表的绝对路径，每行一个十进制 EV_KEY 键码和一个逻辑键，以空白分隔，支持 # 注释 |

后两个变量需成对提供。比如测试表可写成 `20 LB` 和 `21 RB` 两行，实际数值由硬件层提供。允许 MENU、LB、RB、LT、RT、UP、DOWN、LEFT、RIGHT、A、B、X、Y、L3、R3。未知键名、重复键码或空表会拒绝启动输入宿主。宿主只在启动时读表一次，随后阻塞读取按下和释放，忽略系统重复事件。换设备或改表后需重启宿主。设备断开时输入宿主退出，当前版本不支持自动热插拔重连。

`ab-de --stdin` 可直接接收每行一个逻辑键名，释放时加 `-` 前缀，便于测试。设备键表不进入 Recipe 或 Agent 上下文。应用映射与全局路由仍分别由 Recipe 和 AB Core 负责。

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

AB Recipe 独立于桌面宿主。每个应用用同一份声明描述动作、启用条件、手柄绑定和助手说明。个人覆盖可以新增启动命令、编辑器指令或应用动作。手柄路径只查本地动作表。普通 RT 的语音经转写后进入 Agent，LT + RT 则直接听写。对普通 RT 的请求，Agent 可以选择听写、请求动作、查找能力或澄清。

[开发联调说明](dev/README.md) 介绍豆包语音、DeepSeek 与独立 Recipe 示例。浏览器演示与真实服务分离。

## 产品约定

- **工作区就是桌面。** 有窗口就回到工作，无窗口直接打开启动器。没有图标主页。
- **完全取消指针模式。** 依靠方向焦点、明确动作、快捷键与应用接口操作。无法操作的控件明确标出能力缺口，不模拟坐标点击。
- **助手全局可用。** 语音和文字表达同一个任务。结果在目标应用中可见、可改，手动修订优先。高风险操作必须明确授权。
- **原生 Wayland。** 采用上游 niri，不维护另一套窗口管理实现。普通 PC 与掌机共享交互逻辑。

[设计报告](docs/AB-DE.pdf) · [交互与跨应用设计](docs/interaction.md) · [原型验收清单](docs/checks.md)

## 参与与许可

欢迎提交具体操作序列、期望结果和实际落点。请使用虚构文件名及内容，避免附带私人屏幕、设备凭据或真实工作材料。

[MIT](LICENSE) 适用于本仓库内容。niri 是独立的上游项目，遵循其自身许可。
