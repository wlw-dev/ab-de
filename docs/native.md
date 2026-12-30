# Linux 应用目录与联合验收

## 宿主与共享接口

- 以同级 Core 工作树的 `directory::AppDirectory::replace_node`、`EntryKey`、`RecipeLink`、`select/resolve` 为目录合同。需要维护方提供含这些接口的固定修订。真实入口、文件代次、GIO 激活、可见性、授权、窗口和故障反馈由 DE 保管。应用清单留在本机。
- 两个宿主共用 Core 的 `manual_bindings`、`project_state`、`prepare_action` 和公开上下文。请保留手动与 Agent 来源区分、未知字段默认停用、依赖摘要复核。Bridge 协商、进程组、权限及目标时效在各宿主核验。第二个实际使用方接通后再提取 Linux PTY 身份和带代次的回执通道。
- 组合草稿的授权、文件选择、取消、受控子进程与发布由 DE 负责。Core 已有计划展开及结果断言，需要稳定的计划与证据输入合同，便于后续用共享校验替换 Python 探针条件判断。不能把宿主文件描述符、系统路径、授权或凭据迁往另一节点。

## 从登录到打开应用

[安装暂存脚本](../install-session)要求分别构建宿主和 Pi 工作进程，生成发行版可打包的 `/usr/lib/ab-de` 与 `/usr/share/wayland-sessions/ab-de.desktop`。登录管理器调用 [login](../session/login) → [start](../session/start) → niri → `ab-de`。不会修改系统默认目标、其他会话、用户服务或联网设置。无会话总线时尝试 dbus-run-session。正式登录在 niri 启动后异步向 D-Bus 更新 Wayland 显示与桌面变量，嵌套测试不改变父会话激活环境。需要支持 Wayland 会话的登录管理器和本机 niri、GTK、PyGObject、GtkLayerShell、GIO DesktopAppInfo。终端需要 foot，按键交付需要 wtype。

```sh
cargo build --locked --release
cargo build --locked --release --manifest-path local-agent/Cargo.toml
stage=$(mktemp -d)
DESTDIR="$stage" ./install-session
desktop-file-validate "$stage/usr/share/wayland-sessions/ab-de.desktop"
niri validate -c "$stage/usr/lib/ab-de/config.kdl"
```

交叉构建可借助 `AB_BIN`、`AB_AGENT_BIN` 指定二进制。暂存不安装到当前系统。发行版将暂存树打包后，通过其包管理器确认安装，在登录选择器中选 AB DE。回退时先保存工作，退出并选回其他桌面，再用原包管理器移除对应包。用户文件与授权代次独立保留。现有用户目录部署和 BSP 入口继续可用。更新需一起替换宿主、`launcher.abr` 和全部 Python 会话文件。

系统安装把资源放在只读的 `AB_DE_HOME`，`AB_DE_DATA` 默认指向 `~/.local/share/ab-de`，保存安装锁、版本、授权和临时创作描述。未设置新变量的用户安装继续使用 `AB_DE_HOME`。首次登录附带终端、监视器与设置的描述，未自动批准 Bridge。已有受管目录优先，升级时按[受管安装](recipe-v2.md)显式保留需要的描述。受管文件需通过已记录的摘要，策略缺失时拒绝其增强能力，仍可发现系统应用。

## 本机目录

1. [GTK 启动器](../session/launcher.py)按需创建。[Linux 适配器](../session/native.py)通过 GIO 枚举有效 XDG 入口，遵守当前桌面 `AB`、系统语言、用户覆盖、隐藏与启动条件。已导出到 XDG 的 Flatpak 入口走同一路径。GIcon 缺失时使用系统应用符号。没有扫描 PATH 来自动发布任意命令。
2. 宿主的 GTK 子进程把有效入口 ID、来源路径和关联所需元数据交给[目录适配层](../src/directory.rs)。Core 用本机节点、来源、ID 建快照，按可信描述的 ID 和源摘要去重。显示名称不参与合并。同名项打开前可滚读路径或 Recipe ID。普通 GUI 需要桌面 ID 去掉 `.desktop` 后唯一命中 GUI 匹配值，有启动声明时还要求单一程序一致。多份入口同时指向一个描述时保留独立入口。已运行窗口仍要按 niri 实际 app_id 唯一匹配，不能从图标或标题推断动作目标。增强标志不保证每种动作都有当前能力。
3. 关联 GUI 保留 GIO 启动方式。仅与纯命令等价的 `Terminal=true` 项可以沿用同名受管 foot 启动项，以保留 PTY、模式和 Bridge。带自定义参数、工作目录或 D-Bus 激活的终端入口独立保留。系统描述缺失时依然可用 Recipe 的独立 launch 和虚拟应用。没有自动安装任何软件。
4. 每次打开重新查询。列表可见时通过 [GAppInfoMonitor](https://docs.gtk.org/gio/class.AppInfoMonitor.html) 合并 200 ms 内的变更，重查后按 ID 和文件代次保留焦点。移除、替换、触摸中刷新或正在核对的选择要求重新选择。执行前重新查 ID、路径、文件状态和可见性，宿主核对菜单代次与 Core 选择。GIO 对象留在 GTK 进程。按键不重新枚举目录。原数字菜单兼容仅限旧 Recipe 列表。
5. [GAppInfo.launch](https://docs.gtk.org/gio/method.AppInfo.launch.html) 交付默认启动，公开的 Desktop Action 在核对后由 GIO 交付。两者均不拼接命令，无业务成功回执。窗口出现、焦点改变和应用内部效果分别判断。原生目录未加入助手上下文，RT 仍仅使用现有公开 Recipe 候选。没有授予远端操作或自动安装权限。

### 获取软件

在启动器末尾选择「获取软件」。优先识别当前可见的 AppStream 默认处理器、软件中心入口和 PackageManager 类别。查看名称和实际桌面文件路径，B 或 Esc 可逐层取消。确认打开后在系统界面内搜索目标应用，核对发行版仓库或 Flatpak 来源、权限、下载量与依赖，再由用户确认。安装取消、离线、授权失败和安装进度由该渠道呈现。AB 只反馈入口缺失或交付失败，安装结果以重新发现为准。没有可用中心时提示通过发行版工具或 Flatpak 获取，未实现直接包事务、代输口令或自动提权。软件、Recipe、Bridge 分别安装，`ab-de --install` 不管理系统软件。

### 给 Core 的匿名样例

| 节点 | 来源 | ID | 标题 | 预期 |
|---|---|---|---|---|
| local | /usr/share/applications/example.desktop | example.desktop | 浏览器 | 唯一匹配且程序一致时关联可信 example，保留系统启动 |
| local | /home/test/.local/share/applications/second.desktop | second.desktop | 浏览器 | 独立可选，核对来源 |
| local | /home/test/.local/share/applications/example.desktop | example.desktop | 浏览器 | 覆盖系统同 ID 时替换上一快照，旧选择失效。隐藏覆盖则两个都不列出 |
| local | Recipe | personal-demo | 浏览器 | 独立表单，不因名称相同继承前两项的能力 |

## 给 Server 的 Vim 基线

以 DE 工作树的 [50-vim.abr](../session/recipes/50-vim.abr) 和 [vim.vim](../session/vim.vim) 为一对。按 [packages.json](../bridges/packages.json) 提供签名源，测试由 [online.py](../tests/online.py) 临时签名。不要把联调测试公钥当成生产信任根。

| 输入 | SHA-256 |
|---|---|
| DE revision 5 | `47dc4607df9b0cd7a8f9d8ae4a1b0e93fba3b94620144de8558c8094644a1ee4` |
| org.ab.vim 1.0.3 | `4ea24367329ac54c7a930089474c48464a8879d57bcbcedf8a8b996398092348` |
| 当次同级 Recipe examples/v2/vim.abr，revision 4 | `355c5f8bd6e470f63c8dd698d67ff4a16a85b4de8c009fb464211a6e0015784a` |

本轮两份描述差异为 revision 和 Bridge 精确版本。请 Recipe 维护方统一基准或显式保留版本矩阵。Server 可先用以上 DE 文件做同版本对照。未验证跨端互通。两端实例独立，需各自审核插件、核对前台会话及回读结果。

```sh
for scenario in chain direct panel changed missing monitor note; do
  CASE="$scenario" python3 -B tests/terminal.py ./ab-de ./ab-local-agent
done
for mapping in 21,42,19 42,19,21; do
  AB_TEST_VIM_MAP="$mapping" CASE=direct python3 -B tests/terminal.py ./ab-de
done
# 独立父 Wayland 上，真实嵌套 niri 和 foot
python3 -B tests/writing.py ./ab-de
```

- 普通模式公开 `insert`，A 后同一实例回读 `mode=insert`，只公开 `normal`，B 回到 `mode=normal`。手动方向绑定只在普通模式有效。面板显示手动可用动作，不能拿面板标签充当授权。
- 录入后未保存，隐藏直接退出动作。全局 LT + B 弹出确认，默认继续编辑，保存失败须保留窗口。保存后再关闭、重开和续写，旧文稿原样保留。键盘输入改变 tick 后旧预览失效。切走再切回、连接丢失、伪造未展示动作均拒绝交付。传输回执不证明模式切换，超时不重发。
- DE 核验 niri 窗口 ID、PID、前台组、Bridge 代次和模式。Server 需要用其授权会话、实例、前台组与代次替换窗口证据。远端第一阶段仅开放上述两个手动动作，不继承桌面 Agent、保存、关闭或输入权限。

## 本轮验证范围

![无 Recipe 的 Firefox ESR 与 Mousepad](native-launcher.png)

DE 基点 `fc69af4`，Core `ef9aa33`，Recipe `4b5d026`，均包含当时的未提交修改。Core 基点本身不包含本次目录接口。Linux ARM64 release 宿主 SHA-256 为 `5a5b173994f9a8dccb8cf7131fe227a2090be12af177c00cf8bf9d411d97dc2a`，独立 Pi 为 `7f3fe2692e55d4b08969cb64c3f492e41efe2f191d7ce9e56bc9253484466977`。

| 环境 | 实际检查 |
|---|---|
| macOS ARM64 | 两个 Rust 包 fmt、test、Clippy，桌面 12 项、助手 1 项，Linux musl 交叉构建。Python 3.12 单元测试 37 项，另 1 项 GIO 在 Linux 跑。IPC、evdev、工作区替身 |
| OrbStack Debian 13.8 ARM64 | 暂存系统会话、独立用户安装目录、desktop-file-validate、niri 26.04 配置验证。真实 GIO 读取隔离 XDG 用户与系统目录，覆盖本地化、同名、隐藏覆盖、NoDisplay、OnlyShowIn、NotShowIn、TryExec、缺图、删除和模拟权限拒绝 |
| 无外网的嵌套 Wayland | Sway 无头输出承载真实 niri，临时 HOME、无模型、无手柄、无 abd 依赖。用父会话私有 Unix 套接字注入键盘，实走登录脚本的嵌套分支、Mod + Space、左右切列、Mod + Q、空工作区返回和 Mod + Shift + E 确认退出 |
| 原生应用 | Debian Firefox ESR 153.9.0 与依赖临时解包，测试副本的 Exec 指向隔离启动包装，Icon 指向包内图标。Mousepad 用原系统桌面文件。两者均先无 Recipe 实际打开，之后加入 editor 描述，核对合并入口、增强标记和窗口上下文。软件中心与 Desktop Action 用写入临时标记的桌面入口，实测取消、交付、热增删、同名确认、核对中更新和旧选择失效 |
| 输入、界面与应用 | 七组 Linux PTY 场景、两套 FIFO 模拟 evdev 映射、嵌套 niri 下真实 foot 与 Vim 保存和续写。GTK 触控回调检查 320×320、480×320、720×720、960×540 和 960×640 双倍缩放输出。四主题、语言、设置、动作面板、语音条、虚拟应用及签名安装回归 |
| 离线复用 | Pi 用本地模型替身验证。另在仅隔离网络的普通用户进程中实跑 Vosk、合成中文、嵌套 niri、手动组合取消、语音创作、两段 FFmpeg 转码及副本逐字节校验。用户命名空间会将系统程序所有者显示成 65534，执行器按设计拒绝，因此这项测试只隔离网络并保留原 UID 映射 |

**未覆盖**　实体掌机和第二台设备、真人麦克风、实体触屏与按键、DRM、真实显示管理器选入和回退、系统 D-Bus 激活服务、真实软件中心或 Flatpak 包事务、Fedora / Ubuntu / Arch 及跨端联测。五分钟真机三轮验收尚未完成。无界面服务或网络的应用本身可能另有依赖。

### 复验命令

在独立的 Debian Linux 测试用户下，准备上文暂存树，可用的上游 niri 和独立父 Sway，安装 Mousepad、Firefox ESR、wayvnc。父会话不得使用日常桌面。下面的测试会在父输出发送键盘组合，wayvnc 仅使用权限受限的临时 Unix 路径。可在隔离网络命名空间内启动整个测试环境。测试依赖会话 D-Bus，使用测试专用总线。

```sh
python3 -B tests/test_native.py
AB_TEST_ISOLATED_PARENT=1 dbus-run-session -- python3 -B tests/native_wayland.py \
    "$stage/usr/lib/ab-de/login" /usr/share/applications/firefox-esr.desktop
AB_MENU_ACTIONS=1 python3 -B tests/touch_launcher.py
```

### 成本

在同一台虚拟机的 960×540 父输出，使用 [menu_cost.py](../tests/menu_cost.py) 交替运行改动前后的两份 release，各 5 次。每个目录都包含 `ab-de` 与 `session/`。同一批 9 份描述和系统应用，旧版只展示 Recipe。关闭动效，真实 GTK、模拟 niri 事件流。记录进程启动到 GTK 首次 idle 回调、静置 1 秒和 50 次上下移动的回调，不计实际合成与面板首帧。

| 各轮中位数 | 改动前 | 本轮 |
|---|---:|---:|
| 启动到 GTK 就绪 | 269.34 ms | 317.11 ms |
| 宿主 RSS | 1436 KiB | 1576 KiB |
| 启动器 RSS | 71448 KiB | 72476 KiB |
| 两进程空闲 1 秒 CPU 计时增量 | 0 tick | 0 tick |
| 导航按键至 GTK 回执 | 0.664 ms | 0.687 ms |

启动就绪增加约 48 ms，五轮范围分别为 184–340 和 215–374 ms。虚拟机调度波动大，样本不足以推断实体机延迟。启动器关闭后释放 GTK、监视器、系统图标和目录快照。RSS 含共享页，不等于新增的独占内存。

另加 500 个合成用户入口，在独立时段重复新版 5 轮。宿主和 GTK 的 RSS 中位数分别为 2184、74588 KiB，空闲一秒均为 0 tick，导航回执中位数 0.524 ms。启动中位数 207.59 ms，这组未与旧版交替，不能用来推断增加入口会提速。

随本轮交付的 ARM64 暂存归档 SHA-256 为 `ccc6c4b946c3d1f834bbe864e7cc7794c92af3f550faf89254e2a8a11056f1c3`。仅归档桌面资源、两个二进制、三份基础描述和登录入口，逐文件与工作树核对。发行版运行依赖、浏览器和受管组件另行提供。
