# 语音与意图联调

这里的脚本用已有 WAV 或文字验证服务端链路，不访问麦克风，也不控制真实终端。纸面 Manuscript 和浏览器界面均可离线使用。真实联调需供应商账号，可能产生计费。

## 环境

使用 Python 3.11+，安装本目录 requirements.txt 的依赖。普通示例假设受信任的 ab-manuscript 参考实现与 ab-de 同级。--manuscripts 只替换示例数据的目录。使用 --unknown 可跳过 Manuscript 加载。

通过环境变量 AB_DEEPSEEK_KEY_FILE 与 AB_DOUBAO_KEY_FILE 指向私有凭据文件。也支持 AB_DEEPSEEK_KEY 和 AB_DOUBAO_KEY。模型名由 AB_DEEPSEEK_MODEL 指定。不要在仓库、日志、Manuscript 或前端页面中保存密钥。

```sh
python3 dev/voice_probe.py --text '只听写以下内容：明天上午开会。'
python3 dev/voice_probe.py --wav /path/to/synthetic.wav
python3 dev/voice_probe.py --unknown --text '帮我查询这台机器的 CPU 型号。'
```

音频要求 16 kHz、单通道、16 位 PCM WAV，最多 30 秒。豆包接收音频，DeepSeek 接收转写文字、全局提示及当前示例的动态资料。文字模式跳过转写。默认模拟 Bash 空提示符，不会读取用户当前终端或文件。仅用允许发送到相应服务的测试输入。

输出只包含阶段耗时、文本长度、意图类型及选中的动作 ID。候选类型为 action、dictate、discover、clarify。未知动作直接拒绝。discover 只表达需要发现能力，尚未接入搜索或自动安装。此代码只用于联调。

## 发行前的设置界面

在系统设置中提供“语音识别”和“全局助手”两个独立的提供商配置区。每项提供模型或资源 ID、凭据输入、用合成数据测试、显示错误、替换和删除。清楚提示发往各服务的数据与费用。凭据由用户本机的密钥服务保存，界面只显示连接状态。无凭据或网络不可用时仍能切窗和使用本地动作。[桌面设置页](../README.md#系统设置与语音)已支持两个服务的密钥输入、替换与删除。目前使用用户私有的配置文件，密钥服务、资源选择与独立试连仍待实现。开发脚本与正式桌面的凭据来源分开。

## 性能

按键热路径不调用网络。开发脚本以整段文件测试，耗时不能代表按下 RT 后的实际交互。产品需分别观测录音时间、松手后转写时间、推理首个可用动作及实际交付时间。优先验证按住期间分片上传、复用连接、按需拼装上下文，并对比待机功耗。

可在 ab-manuscript 中先执行 `python3 ab_manuscript.py examples/bash.abm --overlay user/bash.abm --build /tmp/ab-bash-demo`，目标目录需尚不存在。联调脚本加 `--cache /tmp/ab-bash-demo` 后只读取本机导入生成的 agent.json，无需读取手柄、执行、启动或索引段。仅用于可信本地缓存，当前状态固定为 Bash 空提示符。LT + RT 由宿主单独转写，本脚本只模拟普通 RT。
