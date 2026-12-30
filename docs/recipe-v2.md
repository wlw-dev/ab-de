# Recipe v2 在 AB DE 中的实现

同一份描述驱动手动界面和助手提议。桌面掌握真实目标、权限和最终交付。示例的应用名、状态值、按键语义与转码参数只在 [描述目录](../session/recipes) 或应用侧组件内维护。

```mermaid
flowchart TD
  File["用户选择 .abr"] --> Validate["Core 校验类型、引用和依赖"]
  Validate --> Installer["核对受信源、签名、代码、权限"]
  Installer --> Active["原子激活受管代次"]
  Active --> Catalog["会话目录"]
  Catalog --> Input["当前目标与动作"]
  Catalog --> Panel["按需生成原生表单"]
  Input --> Manual["手柄或键盘"]
  Input --> Context["公开上下文"]
  Context --> Proposal["Local Agent 提议"]
  Manual --> Gate["宿主授权与目标复核"]
  Panel --> Gate
  Proposal --> Gate
  Gate --> Bridge["受管进程内 Bridge"]
  Gate --> Direct["通用 Wayland 按键"]
  Gate --> Process["受控进程与探针"]
  Bridge --> Receipt["关联回执或状态回读"]
  Direct --> Unverified["交付未验证"]
  Process --> Receipt
```

## 安装与维护

先完成 [桌面安装](../README.md#构建与运行)。依赖源由管理员或用户独立指定，不能从 .abr 读取。当前没有配置生产源。首次信任用独立获取并核对过的源文件，字段为 url 和 public_key，分别是 HTTPS 根地址和 PEM 格式的 Ed25519 公钥。测试允许回环 HTTP。切勿把随下载物返回的公钥直接当作信任根。

```sh
base="$HOME/.local/share/ab-de"
"$base/bin/ab-de" --install --source "$HOME/ab-source.json" session/recipes/10-terminal.abr
"$base/bin/ab-de" --install session/recipes/50-vim.abr
"$base/bin/ab-de" --install session/recipes/20-monitor.abr
"$base/bin/ab-de" --install session/recipes/70-ffmpeg.abr session/recipes/75-copy.abr session/recipes/80-compressor.abr
```

也能一次显式选择多份描述。仅在需要新授权时核对变更并输入 yes。终端和编辑器各自拉取插件。无需再复制脚本、改用户启动配置或为每次启动重新审批。系统命令由发行版提供。基础程序缺失时检查安装提示或菜单，不会自动提权。插件以应用用户的完整权限运行，协议声明不能限制插件自身的文件与网络访问。

- 来源发布 `index.json`、其原始字节的分离签名 `index.sig` 及单文件制品。索引包含整数 format 1、Unix 秒 expires、packages。按[组件元数据](../bridges/packages.json)为每项补上制品原始字节的 sha256。协议、字段及方法须与握手一致。组件可单独发布。受管脚本只允许文件名，禁止重定向。制品、索引各限 256 KiB。使用 OpenSSL 3 验签。见[签名源集成测试](../tests/online.py)。
- Vim 示例修订 5 对应 Bridge 1.0.3。保存和打开文稿时读取桌面语言，支持中英文反馈。保留手动文稿操作 document.save 和 document.recent。组件自行选择文稿目录和文件名，不接受调用端路径。升级时由可信源发布新版组件并审批对应描述，旧会话继续使用原组件。
- 安装器用精确版本解析依赖，记录引用者、源、摘要、命令和安装版本。命令入口限定 /usr/bin，受管启动模板用固定参数和组件文件路径，只在 AB 会话调整 PATH。用户别名、函数和自定义 PATH 可能跳过桥接，缺少握手时禁用关联能力。用户 .bashrc、.vimrc、插件和旧应用目录不被修改。
- 同版本已安装时校验本地副本并复用。发布更新须修改组件版本和引用它的描述。多方共享的版本有冲突时需一起升级。用 `ab-de --install --remove 定义ID` 移除一份描述。最后一个引用移除后，新代次不再包含该组件。旧代次保留在 versions 供回滚和仍在运行的会话使用，目前不会自动回收。用 `ab-de --install --rollback` 复核并恢复上一代。没有离线分发包或后台更新。
- 当前代次通过 current 符号链接原子切换。新桌面会话固定使用 current/apps。启动前会复核脚本和入口摘要。组件丢失或损坏时整组停用，保留普通终端。未创建 current 时保留 AB_RECIPES 旧目录。首次迁移要把希望保留的其他可信描述一起加入安装。旧专用动作名需要换成 v2 协议声明，不能直接获得执行权。旧会话不会被强制关掉。

## 协作协议

[终端宿主](../src/terminal.rs) 通过权限 0600 的同用户 Unix 套接字关联 foot、会话首进程和真实前台组。检查 SO_PEERCRED、父进程、TTY、会话、启动时间、可执行文件、受管组件路径和注册能力。进程能以用户身份运行插件，协议不能防御已控制同一用户或应用进程的攻击者。

- R 注册后 exec。H 是常连接，P 是拉取式注册。握手带 ab.bridge@1、fields 和 capabilities。常连接每行 JSON 最多 8192 字节，按 epoch 和 id 关联，100 毫秒内没有有效回执就丢弃连接。切换目标撤销待办，重连不重放。普通应用按键通过长度 8 的工作队列交付，超过 150 毫秒丢弃，空闲没有定时状态读取。
- state.get 只采集声明且协商通过的字段。宿主复核 require 后发送 input.key、input.text 或 app.close。插件再检查本地模式与未保存状态。Agent 只能提议已批准、显式公开且有回读条件的无参按键动作。验证期间只限次回读，不重复发送动作。输入权限由 text.insert、条件和真实通道共同决定。
- 受管 Readline 通过 F7 唤醒，一次性请求只向原前台会话的受管助手释放。terminal.exec 接受本次安装中明确批准的固定程序，保留原工作目录和作业控制。提示符是否为空由 Readline 在绑定执行时判断，已有输入不提交也不清空。听写按光标字节位置插入且不带回车。此路径与普通 wtype 键盘交付缺少业务回执，不能当作已验证。窗口复核与键盘交付间仍有竞态。
- 远端设备与音量适配器目前只有合约和模拟测试。未实现通用远端传输、全套 D-Bus、AT-SPI 服务或跨端授权。原生助手保持独立，语音与文字使用不同的模型入口，共用宿主确认与复核。

## 虚拟应用

[压缩器](../session/recipes/80-compressor.abr)选择一个源文件和一档预设。[服务描述](../session/recipes/70-ffmpeg.abr)包含完整 CLI 和结果断言。通用 [进程执行器](../session/process.py) 不识别业务名称。生成界面只使用参数、标签和可选提示。文件元数据显示实际大小，不运行缩略图命令。大屏使用分段选项，小屏自动换为选择列表。

![720 像素表单，离屏 Wayland](compressor.png)

![320 像素表单，离屏 Wayland](compressor-small.png)

宿主要求调用链中每份定义都有独立核准的完整文件摘要。只开放本机手动确认，拒绝模型、远端和未经批准的执行或探针。argv 不经过 Shell。系统程序须为 root 拥有、普通且不可由组或其他用户写入。只通过已授权文件描述符传递资源。输出在同一目录私有暂存，验证后以硬链接无覆盖发布。需要 Linux /proc 和支持硬链接的可写文件系统。限制总时长 120 秒，探针单独限时，JSON 至多 64 KiB，运行期间检查 1 GiB 输出上限。大小检查不是内核磁盘配额。没有为任意不可信程序提供沙箱，必须审阅计划、选项和依赖。真实结果只证明相应断言。

## 一句话生成应用

在受管桌面提前核准所需能力。文字和语音创作另需安装 Pi 工作进程并启用助手创作。示例只需上述转码与复制两份 Recipe，以及系统提供的 ffmpeg、ffprobe、cp 和 stat。没有 Bridge 源也可安装这两份。当前版本不会为草稿下载新程序、获取 Bridge 或扩大授权。

1. 在启动器按住 RT 说「帮我做一个视频压缩后自动备份的小应用，压缩文件和备份都给我」，松开 RT。语音入口需要麦克风和豆包或离线识别。文字入口在系统设置中启用，系统可用 `AB_LOCAL_AGENT` 覆盖，可通过同一会话的 `ab-de --ask` 提交。LT + RT 仍然只听写。
2. [本地搜索](../session/local_agent.py)按短说明、动作名、枚举标签与公共语义筛选。配置了模型时最多发送六项候选。无密钥时根据动作与选项的显式顺序做有限的本地匹配，不能理解任意自然语言。Pi 只能返回标题、动作顺序和枚举选项。首版接受一至四个不重复、显式公开且可组合、无状态前提的受控进程动作。每步有一个资源输入，其余参数限枚举。第一步的枚举成为可调参数，其他步骤使用草稿确定的值。缺少候选、依赖、权限或参数无法匹配时须停止。
3. [宿主](../src/creation.rs)从受管目录重新推导完整描述，校验引用、修订、参数、系统程序、文件摘要和返回值，使用占位句柄演练。演练不读用户文件，不运行进程计划。预览显示名称、步骤、默认选项和新文件数量。B 取消，A 批准安装。重复名称不替换现有应用。安装器在锁内复核旧版本、授权和唯一新增描述，激活后刷新菜单并打开 GTK 表单。当前首次创作请先退出其他表单。
4. 选择本地视频和画质，再确认本次运行。默认标准画质会生成同目录的 `<原名>-standard.mp4` 与 `<原名>-standard.bak`，备份内容仍是 MP4。第一步验证视频流和包数。第二步重新取得文件句柄，验证非空并按 256 KiB 分块逐字节核对。两者均禁止覆盖。第二步失败会保留第一份文件，B 可取消后续操作。再次从 Menu 打开只需本机依赖。

[手动组合](m5-builder.png) · [安装预览](m5-preview.png) · [生成表单](m5-form.png) · [结果页](m5-results.png)

### 手动创建与界面合同

启动器仅在已发现可组合能力时提供「新建应用」。[组合面板](../session/workshop.py)从动作声明展示控件和枚举，无需助手或凭据。先选的动作排在上面，点已选动作可移除。安装前由同一个 `--draft` 校验并提供步骤摘要。检查失败时保留手动选择。预览帧绘制完成后才接受安装确认。重名拒绝覆盖。安装完成后由更新的目录按 ID 打开应用。

[任务面板控件](../session/sheets.py)与[自动表单](../session/forms.py)共用视觉规范。核对时推导输出路径，预先发现冲突时禁止继续。仍会在实际发布时拒绝覆盖。运行界面只显示执行器已报告的步骤与校验状态。结果显示保存位置、文件大小和第一份结果相对输入的体积变化。未完成时显示已保留的文件。原文件状态按文件身份、大小和时间戳复核。副本按字节验证。

当前 [OrbStack 验收](../dev/orbstack/README.md) 包含真实离线识别与嵌套 niri 下的两次处理。另用正式 Pi 进程和本地 SSE 替身验证模型分支、撤销授权和重复名称。云端模型、真人语音与实体手柄仍需同机复验。

## 复验

```sh
python3 tests/test_capabilities.py
python3 tests/test_composition.py
python3 tests/online.py ./target/release/ab-de
for scenario in chain monitor direct changed note missing panel
do
  CASE="$scenario" python3 tests/terminal.py ./target/release/ab-de ./local-agent/target/release/ab-local-agent
done
# 在隔离 Wayland 会话中测试，写作测试还需要 niri、foot、Vim 和本机回环签名源
AB_TEST_PANEL=1 python3 -B tests/actions_gtk.py
python3 -B tests/writing.py ./target/release/ab-de
python3 tests/virtual.py ./target/release/ab-de
python3 tests/virtual.py ./target/release/ab-de --gtk
python3 tests/virtual.py ./target/release/ab-de --gtk --no-ui
python3 tests/creation.py ./target/release/ab-de ./local-agent/target/release/ab-local-agent
SPEECH=1 python3 tests/creation.py ./target/release/ab-de ./local-agent/target/release/ab-local-agent
```

第一项需要同级 ab-recipe 与 PyYAML。其余在 Debian 13 ARM64 上运行，GTK 项需已启动的 Wayland 会话。测试源、HOME、签名密钥、模型、niri、foot 外壳和手柄为隔离测试环境。实际使用 Linux PTY、Bash、Vim、htop、HTTP 下载、OpenSSL、FFmpeg、FFprobe、cp、stat 和 GTK。320 与 720 像素截图来自无头 Sway。没有在掌机验证这一版。

Mac ARM64 release 基准对九份描述新进程导入五次，中位数约 1.20 ms。100 万次内存动作解析中位数 21.0 ms。示例 Core 上下文 202 字节。模拟速记本静置 0.5 秒时额外状态调用为零。上述数据不含窗口合成、真实手柄时延或模型推理。

ARM64 Debian 13 容器一次速记本用例中，宿主进程 VmRSS 为 1280 KiB，空闲半秒 CPU 时间增量为 0 个时钟节拍。50 次 C 通道上下文读取中位数 0.117 ms，包含模拟窗口查询、真实前台身份检查和应用侧模拟状态回复。样本不含应用、GTK、合成器或模型进程的内存，不能据此推断掌机整机消耗。
