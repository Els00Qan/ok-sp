<div align="center">

<img src="icons/ok-sp.png" alt="OK-SP" width="108">

# OK-SP · 白银之城助手

在 Windows 上通过画面识别和模拟鼠键操作，完成《白银之城》里的重复任务。  
基于 [ok-script](https://github.com/ok-oldking/ok-script) 窗口采集和本地中文 OCR。

[![Windows x64](https://img.shields.io/badge/Windows-x64-0078D4?logo=windows)](https://github.com/Els00Qan/ok-sp/releases)
[![标准版](https://img.shields.io/badge/标准版-v0.1.0-3C8061)](https://github.com/Els00Qan/ok-sp/releases/tag/v0.1.0)
[![反馈](https://img.shields.io/github/issues/Els00Qan/ok-sp?label=问题反馈)](https://github.com/Els00Qan/ok-sp/issues)

**[下载 Windows 便携包](https://github.com/Els00Qan/ok-sp/releases/download/v0.1.0/OK-SP-Standard-win64.zip)**　·　[使用说明](使用说明.md)　·　[版本记录](https://github.com/Els00Qan/ok-sp/releases)　·　[反馈问题](https://github.com/Els00Qan/ok-sp/issues/new)

</div>

> [!WARNING]
> 本项目由玩家独立维护，与游戏官方及其他 OK 系列项目无隶属关系。自动化操作可能违反游戏规则，也可能因画面识别错误而消耗游戏资源。请先了解相关规则，自行决定是否使用。首次运行请在旁观察，**按 F8 停止任务**。

## 📥 下载与使用

1. 在 [Releases](https://github.com/Els00Qan/ok-sp/releases) 下载 **`OK-SP-Standard-win64.zip`**。GitHub 自动生成的 Source code 压缩包供开发者使用。
2. 将压缩包完整解压到可写目录，双击 `ok-sp/ok-sp.exe`。无需另装 Python。升级前请保留 `data/config/settings-standard.json`。
3. 使用中文 PC 客户端、默认键位和 16∶9 画面，最低 1280 × 720。进入「窗口采集」点「仅识别一次」，核对预览。
4. 在「任务」中选择手动任务，或打开所需的触发任务后按 **F8**。**Esc** 保留给游戏。

### 助手更新

标准版启动时在后台检查 GitHub 正式版。发现新版后，等任务结束并切回助手再提示。选择「下载并安装」后，助手会校验 SHA-256、替换程序并重启，保留个人设置与日志。选择「稍后再说」可以继续使用当前版本。

在「设置」可关闭启动检查，在「关于」可随时手动检查。无法联网时，已安装的功能仍可使用。手动更新和回退方法见[使用说明](使用说明.md#助手更新)。

## ✨ 主要功能

<img src="icons/daily.png" alt="标准版深色界面中的日常一条龙设置，清体力默认关闭" width="100%">

### 日常一条龙

按需勾选步骤。已有角色进入游戏后，也可以关闭启动步骤直接开始。

| 步骤 | 处理内容 |
| --- | --- |
| 启动游戏 | 识别官方启动器、更新确认、重启与进入游戏。遇到登录或验证码时暂停提醒。 |
| 免费奖励 | 识别开幕签到、十四日推演和阶段计划当前页的可领取奖励。 |
| 历练 | 从 F2「待办事项」第二页选分类、副本、难度。按预算领取，支持优先双倍。 |
| 活跃奖励 | 检查「城中漫游」20 至 100 点的五档奖励。 |
| 大月卡 | 在「侦探行令」先收取纪事经验，再领取行录等级奖励。不会购买等级或解锁付费档。 |

> [!TIP]
> **清体力默认关闭，每次启动任务都要单独开启。** 例如选择「手法积累 → 英雄的道路」，设置 90 点预算并优先双倍。若每份 30 点且余额充足，先领双倍，再领单倍。脚本不购买体力，金额或倍率无法核对时会停止。详见[副本分类与消耗](使用说明.md#历练分类和预算)。

### 战斗、剧情与小游戏

| 任务 | 使用方式 |
| --- | --- |
| 自动战斗 | 在大世界检查游戏简化模式。战斗中前台普攻，支持黄光化解、红光闪避。切出游戏会暂停并松开普攻。 |
| 希尔伯特旅馆 | 识别房间进度，可靠近沙漏并触发战斗。选门、选卡和商店由玩家操作。 |
| 对话与任务 | 可分别开启对话推进和跳过剧情，跟随任务标记移动。分支选择需要手动处理。 |
| 红藤秘弈 | 出牌建议、重复本关、逐关挑战或失败重试，可单独设置领取预算。 |
| 咖啡工坊 | 支持日常营业和峰值营业。可只制作，或按预算领奖。 |
| 皇家骑术竞技赛 | 四条赛道可选。沿用当前骑手，根据路线参考执行两圈。 |

<details>
<summary>查看自动战斗和红藤秘弈的设置</summary>

<img src="icons/auto_combat.png" alt="自动战斗、化解和闪避设置" width="100%">
<img src="icons/vine.png" alt="红藤秘弈挑战模式和领奖设置" width="100%">

</details>

## 🔧 常见问题

**能在后台运行吗？** 部分任务支持后台窗口采集和消息输入，游戏可能忽略消息。红藤秘弈的鼠标归位模式会短暂移动系统光标。日常一条龙和自动战斗请保持游戏在前台。最小化可能导致画面停止更新。

**只有预览，没有操作？** 先检查助手顶栏是否显示「仅识别」。建议优先以普通权限运行。游戏权限更高时，需让助手与游戏权限一致。确认游戏画面没有被弹窗遮挡。

**会改动游戏设置吗？** 自动战斗和历练会通过游戏设置界面检查简化模式，关闭辅助化解，开启四项进攻辅助。退出助手后这些选项会保留。如不需要，请在游戏中自行恢复。

**哪些场景已经验证？** 当前为标准版首个预览版本。已进行离线回放、流程测试和解压启动自检。全流程尚未逐个副本实机验收，游戏更新、界面缩放和地图障碍均可能影响识别。

## 💻 从源码运行

使用 Windows x64 和上方便携包中的运行环境。打开源码根目录，在 PowerShell 中把第一行改为你解压出的路径。

```powershell
$python = 'D:\Tools\ok-sp\data\python\python.exe'
& $python -E -s -X utf8 app.py --self-test
& $python -E -s -X utf8 -m unittest discover
& $python -E -s -X utf8 app.py
```

`requirements.txt` 记录本次构建使用的 Python 包。窗口采集还需要便携包中的 `data/repo/ok`，请保留它与 `data/python` 的相对位置。使用同一解释器执行 `build_standard.py` 可重新生成便携包，需要 Windows .NET Framework 的 C# 编译器。

## 💬 反馈与致谢

提交 [Issue](https://github.com/Els00Qan/ok-sp/issues/new) 时，请附上版本号、分辨率、任务名和复现步骤。截图请先遮挡 UID、角色名和个人路径，避免上传完整日志与账号信息。

感谢 [ok-script](https://github.com/ok-oldking/ok-script) 的窗口采集支持、[sp-auto-coffee](https://github.com/Qian0318/sp-auto-coffee) 的咖啡工坊实现，以及 [OK-WW](https://github.com/ok-oldking/ok-wuthering-waves) 和 [OK-NTE](https://github.com/ok-oldking/ok-nte) 的界面及任务组织参考。详见[第三方组件说明](THIRD_PARTY.md)。
