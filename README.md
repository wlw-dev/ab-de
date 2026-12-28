# AB DE

AB Desktop Environment 是面向 Linux 掌机的原生 Wayland 桌面。上游 [niri](https://github.com/niri-wm/niri) 管理滚动平铺、动画和焦点环，[AB Core](https://github.com/wlw-dev/ab-core) 负责 Manuscript 目录与输入路由，启动器是按需运行的 GTK 3 Layer Shell 窗口。

![720 × 720 真机启动器](docs/launcher.png)

## 掌机 MVP

已在 RG Cube XX 的 Debian 13 ARM64、720 × 720 面板上启动 niri 26.04，验证了手柄打开启动器和在 foot 中启动 htop。当前支持 H700 Gamepad 的 Linux 64 位事件格式。其他设备需补充映射。

| 按键 | 实机行为 |
|---|---|
| Menu | 打开或收起启动器。打开时重新扫描应用目录 |
| LB / RB | 关闭浮层并向左 / 右聚焦一列 |
| LT | 按住查找 fn 层绑定，未定义时留空 |
| RT | 全局预留。当前会话未接入录音和 Agent |
| 方向键、A/B/X/Y、L3/R3 | 由当前应用的 Manuscript 决定。Start、Select 留空 |

启动器的 [独立 Manuscript](session/launcher.abm) 定义上、下、A 打开、B 取消。进入终端后 A 和 B 均为空。系统监视器自行将 B 映射为 window.close，按已核对的窗口 ID 请求 niri 关闭。文件管理器定义 A 打开、B 返回上级目录。

### 从 Manuscript 启动应用

将可信的独立 [AB Manuscript](https://github.com/wlw-dev/ab-manuscript) 放入 `~/.local/share/ab/manuscripts/`，按 Menu 刷新。可以用 `AB_MANUSCRIPTS` 覆盖目录。只扫描顶层普通文件，按文件名排序。含 launch 的条目进入启动器，隐藏文件、软链接和纯能力描述不列入。重复 ID 停用。参见 [四个完整示例](session/manuscripts)。

```yaml
---
version: 1
id: monitor
kind: tui
match: [htop]
launch: {title: 系统监视器, requires: [htop], argv: [htop]}
actions:
  quit: {label: 退出, when: {}, run: {type: app.action, name: window.close}}
bindings:
  - {trigger: {kind: press, key: B}, action: quit}
---
```

只加入自己审核过的文件。启动参数由当前用户执行。此版本不会自动安装软件，缺少命令会在菜单提示。TUI 和 CLI 通过 foot 分别启动，GUI 直接启动。只支持有限的按键转发，未校验的模式条件不会生效。会话按启动窗口身份匹配，尚不能识别任意 Bash 子进程、远端进程或确认按键交付。当前不提供录音、指针模式、自动生成 Manuscript 或开机接管。

### 构建与运行

在同级目录检出 ab-core。需要 Rust 2024 工具链，目标机需有 niri、foot、wtype、Python 3、PyGObject、GTK 3 与 GtkLayerShell 0.1 的 GI 绑定，以及游戏手柄读取权限。示例依赖 bash、htop、thunar 和 mousepad。

```sh
git clone https://github.com/wlw-dev/ab-core.git
git clone https://github.com/wlw-dev/ab-de.git
cd ab-de
cargo test --locked
cargo build --locked --release
python3 tests/launcher.py target/release/ab-de
base="$HOME/.local/share/ab-de"
apps="$HOME/.local/share/ab/manuscripts"
mkdir -p "$base/bin" "$apps"
install -m755 target/release/ab-de "$base/bin/"
install -m755 session/start "$base/"
install -m644 session/config.kdl session/rgcubexx.kdl session/launcher.py session/launcher.abm "$base/"
cp -n session/manuscripts/*.abm "$apps/"
niri validate -c "$base/config.kdl"
```

在本地活动文本终端运行 `~/.local/share/ab-de/start`。启动时自动打开应用列表。外接键盘可按 Mod+Shift+E 退出会话。退出会关闭当前会话的窗口，请先保存工作。默认启动目标不变。若自行编译 niri，可以把二进制放到 `$base/bin/`。掌机测试使用官方 v26.04 源码和锁定依赖，在 Debian 13 ARM64 构建容器运行 `cargo build --release --locked --no-default-features --bin niri`。

### RG Cube XX 的显示设置

设备树匹配 `anbernic,rgcubexx` 时，启动脚本选择 [掌机配置](session/rgcubexx.kdl)。使用 Smithay 的传统 DRM 提交路径，禁用硬件光标平面、直接扫描输出与动画，等待帧渲染完成再提交。上游 niri 管理窗口、布局和焦点环。其他设备继续使用通用配置。调试选项是针对 niri 26.04 验证的，升级前应重新检查。

实机曾出现整机失联、niri 收到 SIGILL 与 DRM 属性读取错误。使用 niri 的 Spawn 接口反复启动应用时，测试机的 7.2.0 内核还在回收进程内存时报告两次 Oops。当前版本由 Rust 宿主直接执行参数数组并回收子进程。改动后曾完成两轮启动与切窗，但另一次重复启动监视器时系统又失去响应。根因待查，当前版本不适合承载未保存的工作。这里的设置用于兼容性测试，保留文本启动。不要在未验证的设备上直接启用开机接管。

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
