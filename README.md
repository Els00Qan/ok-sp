<div align="center">

<img src="icons/ok-sp.png" alt="OK-SP" width="108">

# OK-SP · 白银之城助手

在 Windows 上通过画面识别和模拟鼠键操作，完成《白银之城》里的重复任务。  
基于 [ok-script](https://github.com/ok-oldking/ok-script) 窗口采集和本地中文 OCR。

[![Windows x64](https://img.shields.io/badge/Windows-x64-0078D4?logo=windows)](https://github.com/Els00Qan/ok-sp/releases)
[![标准版](https://img.shields.io/github/v/release/Els00Qan/ok-sp?label=标准版)](https://github.com/Els00Qan/ok-sp/releases/latest)
[![反馈](https://img.shields.io/github/issues/Els00Qan/ok-sp?label=问题反馈)](https://github.com/Els00Qan/ok-sp/issues)

</div>

## ⚠️ 第三方插件与辅助工具使用警告

OK-SP 是玩家独立维护的第三方自动化工具，与《白银之城》官方无关。它通过画面识别和模拟键鼠操作执行任务。

《白银之城》游戏内「游戏公告 → 公平运营声明」在「破坏游戏公平性的行为」中列出以下禁令。

> 禁止使用第三方辅助工具，或自动挂机、模拟操作、修改数据等软件。

**OK-SP 的自动操作属于公告明确禁止的行为。无论在前台还是后台运行，都可能导致账号受到限制或封禁。** 请遵守游戏规则，勿在游戏中使用自动化功能。具体处罚以游戏官方公告为准。

识别错误还可能造成误点击或意外消耗游戏资源。任务运行时按 **F8** 即可停止。

[项目主页](https://ok-script.com/ok-sp/)　·　[查看已发布版本](https://github.com/Els00Qan/ok-sp/releases)　·　[使用说明](使用说明.md)　·　[反馈问题](https://github.com/Els00Qan/ok-sp/issues/new)

## v0.2.0 标准版

[下载 v0.2.0](https://github.com/Els00Qan/ok-sp/releases/tag/v0.2.0) · [迁移设置](使用说明.md#助手更新)

- 改用 PyAppify 管理安装、更新和修复。便携版和 HTTP 安装版支持 Mirror酱及 GitHub，窗口采集改用 ok-script 3.0.27。
- 完整安装版使用 PyAppify 原生启动器。便携版和 HTTP 安装版直接进入助手，可从设置打开更新管理器。首次进入助手可选择《白银之城》官方启动器，此后在「设置 → 游戏启动器」修改。
- 每日任务优先领取城中漫游，再检查大月卡和阶段计划。补活跃可分别关闭。开启时按条件最多做一局 10 点峰值营业、使用一个库存最多的绿底消耗品。
- 红藤秘弈可自动进入牌桌和接手途中界面。咖啡工坊支持自动前往、连续制作与独立领奖开关。希尔伯特旅馆改为手动启动。皇家骑术竞技赛仍未实现。
- 支持 16∶10 和带黑边的窗口，保留深浅主题、游戏窗口设置和本地更新记录。
- v0.1.x 请解压到新目录。关闭旧助手后，将旧版 data/config/settings-standard.json 复制到新版 data/apps/ok-sp/working/ 即可迁移配置。

[查看各阶段的更新记录](CHANGELOG.md)

## 📥 下载与使用

### 下载哪个文件 / Which file to download

在 [最新正式版 / Latest release](https://github.com/Els00Qan/ok-sp/releases/latest) 选择一种安装方式。无需另装 Python。

| 文件 | 适用场景 | Description |
| --- | --- | --- |
| `*-http-update.exe` | **推荐初次安装。** 可用 GitHub 或 Mirror 酱更新。 | Recommended installer with GitHub and MirrorChyan updates. |
| `*-setup-<版本>.exe` | 需要 PyAppify 启动器和 Git、pip 更新。 | Full installer with the PyAppify launcher. |
| `*-full-v<版本>.zip` | 便携版，完整解压后双击 `ok-sp/ok-sp.exe`。 | Extract the whole ZIP and run `ok-sp/ok-sp.exe`. |
| `*-update.json` | 助手自动读取，无需下载。 | Update manifest, read automatically. |

如果 GitHub 下载较慢，可从 [百度网盘](https://pan.baidu.com/s/1bZzuUSgGQz5lQwk7iECnAQ?pwd=xy6b)（提取码 `xy6b`）或 [夸克网盘](https://pan.quark.cn/s/0c71b7b00bda) 免费下载正式版 HTTP 安装包，文件名为 `ok-sp-v<版本>.exe`。

[Mirror 酱下载](https://mirrorchyan.com/zh/projects?rid=ok-sp&source=ok-sp-github) 需要 CD-KEY。GitHub 自动生成的 Source code 压缩包供开发者使用。

### 使用 OK-Manager 启动

先解压便携版。在 [OK 脚本管家](https://github.com/ok-oldking/ok-manager/releases/latest) 的「项目管理 → 添加项目 → [自定义脚本](https://github.com/ok-oldking/ok-manager/blob/main/docs/getting-started.md#添加自定义脚本)」中选择 `ok-sp/ok-sp.exe`。这会打开助手，仍需在 OK-SP 中选择任务和管理版本。

### 开始使用

1. v0.1.x 的便携包无法自动升级到 PyAppify 版本，请重新下载。旧设置在 `data/config/settings-standard.json`，退出助手后复制到新版的 `data/apps/ok-sp/working/` 下即可保留。
2. 使用简体中文 PC 客户端和默认键位，窗口至少 1280 × 720，推荐 16∶9 或 16∶10。进入「窗口采集」点「仅识别一次」，核对预览。
3. 在「任务」中选择手动任务，或打开所需的触发任务后按 **F8**。**Esc** 保留给游戏。

### 助手更新

便携版和 HTTP 安装版由 [PyAppify](https://github.com/ok-oldking/pyappify) 打包，启动时在后台检查正式版。发现新版后，等任务结束并切回助手再提示。选择「下载并安装」后仍可继续使用助手：已填写 Mirror酱 CD-KEY 时从 Mirror酱下载，否则从 GitHub 下载。SHA-256 校验通过后，助手会等任务结束且窗口在前台时安装并重启，保留个人设置与日志。选择「更新管理器（CD-KEY）」可填写 CD-KEY 或切换版本。选择「稍后再说」可以继续使用当前版本。

在「设置」可关闭启动检查，在「关于」可随时手动检查。无法联网时，已安装的功能仍可使用。手动更新和回退方法见[使用说明](使用说明.md#助手更新)。

## ✨ 主要功能

<img src="icons/daily.png" alt="标准版深色界面中的每日任务设置，清体力默认关闭" width="100%">

### 每日任务

按需勾选步骤。已有角色进入游戏后，也可以关闭启动步骤直接开始。

| 步骤 | 处理内容 |
| --- | --- |
| 启动并进入游戏 | 首次进入助手时选择官方启动器，之后可在「设置 → 游戏启动器」更改。自动确认游戏更新、重启和月卡页的继续提示，遇到登录或验证码时暂停。 |
| 领取日常奖励 | 先领城中漫游的 20 至 100 点可领档位。地产协助及历练结束后复查活跃，随后领大月卡纪事、行录等级奖励和阶段计划。 |
| 补充活跃度 | 默认允许最多 10 点空闲行程和 1 个绿底消耗品。可分别关闭。开启任意消耗项时，请核对上限，再点右上角「运行任务」。 |
| 一键地产协助 | 可选。已有队伍时不召回，空闲时派遣两名可用角色协助 12 小时。领取和再次派遣的按钮识别仍待实测。 |
| 历练 | 从 F2「待办事项」第二页选分类、副本、难度。按预算领取，支持优先双倍。 |

> [!TIP]
> **清体力默认关闭，每次启动任务都要单独开启。** 例如选择「手法积累 → 英雄的道路」，设置 90 点预算并优先双倍。若每份 30 点且余额充足，先领双倍，再领单倍。脚本不购买体力，金额或倍率无法核对时会停止。详见[副本分类与消耗](使用说明.md#历练分类和预算)。

### 战斗、剧情与小游戏

| 任务 | 使用方式 |
| --- | --- |
| 自动战斗 | 在大世界检查游戏简化模式。战斗中长按普攻，支持黄光化解、红光闪避。默认切出暂停，可单独允许后台战斗。 |
| 希尔伯特旅馆 | 在「手动」中点击运行，F8 停止。支持靠近沙漏和房间战斗。可选推荐编队、三选一和自动过门（测试）。商店、事件和结算手动操作。 |
| 对话与任务 | 可分别开启对话推进和跳过剧情，跟随任务标记移动。分支选择需要手动处理。 |
| 红藤秘弈 | 自动进桌、中途接手、出牌建议、重复本关、逐关挑战或失败重试，可单独设置领取预算。 |
| 咖啡工坊 | 从大世界自动前往柜台，支持日常营业和峰值营业。「领取奖励」默认关闭，仍可连续制作。开启后按预算领奖。 |
| 皇家骑术竞技赛（暂未实现） | 保留设置入口。 |

<details>
<summary>查看旅馆、自动战斗和红藤秘弈的设置</summary>

<img src="icons/hotel.png" alt="希尔伯特旅馆的自动开战、推荐编队和点击延迟设置" width="100%">

<img src="icons/auto_combat.png" alt="自动战斗、化解和闪避设置" width="100%">
<img src="icons/vine.png" alt="红藤秘弈挑战模式和领奖设置" width="100%">

</details>

## 🔧 常见问题

**为什么自动战斗默认只在前台运行？** 普攻、化解和闪避需要模拟鼠标与键盘操作。切出游戏时暂停，可以避免误操作其他窗口，也能避免在游戏失去焦点后仍持续发送战斗指令。**前台运行也可能被游戏检测到，使用自动化工具可能导致账号警告、限制或封禁。**

**怎样选择后台战斗？** 在「窗口采集」打开「后台运行」，再进入「任务 → 自动战斗」，打开「允许后台自动战斗」并确认风险提示。选择「保持仅前台」或关闭弹窗会维持原来的前台模式。许可仅在本次运行中有效，重启助手后需重新确认。

- 需在前台完成简化模式检查。后台战斗只向游戏窗口发送普攻、化解和闪避消息，游戏可能忽略这些操作。
- 「每日任务 → 历练副本」默认开启历练自动战斗，无需打开全局自动战斗。后台许可也适用于历练战斗。进本、导航、领奖和希尔伯特旅馆仍需前台操作。
- 关闭「允许后台自动战斗」或「后台运行」即可恢复前台模式。按 **F8** 可停止任务。

**其他任务能在后台运行吗？** 部分任务支持后台窗口采集和消息输入，游戏可能忽略消息。红藤秘弈的鼠标归位模式会短暂移动系统光标。自动战斗另有独立的后台开关。请勿最小化游戏，最小化会暂停自动战斗。

**只有预览，没有操作？** 先检查助手顶栏是否显示「仅识别」。建议优先以普通权限运行。游戏权限更高时，需让助手与游戏权限一致。确认游戏画面没有被弹窗遮挡。

**会改动游戏设置吗？** 自动战斗和开启自动战斗的历练会通过游戏设置界面检查简化模式，关闭辅助化解，开启四项进攻辅助。退出助手后这些选项会保留。如不需要，请在游戏中自行恢复。

**哪些场景已经验证？** 已进行离线回放、流程测试和解压启动自检。后台战斗消息已用本地测试窗口验证，尚未确认游戏会接受所有输入。全流程尚未逐个副本实机验收，游戏更新、界面缩放和地图障碍均可能影响识别。

## 💻 从源码运行

使用 Windows x64 和 Python 3.12。在源码根目录的 PowerShell 中执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install --no-deps -r requirements.txt
.\.venv\Scripts\python -X utf8 app.py --self-test
.\.venv\Scripts\python -X utf8 -m unittest discover
.\.venv\Scripts\python -X utf8 app.py
```

`requirements.txt` 列出全部依赖，窗口采集来自其中的 ok-script。推送 `v*` 标签后，GitHub Actions 用 [pyappify-action](https://github.com/ok-oldking/pyappify-action) 构建安装包和便携包并发布到 Releases。正式版同时上传到 Mirror酱（资源 ID `ok-sp`，需要仓库密钥 `MirrorChyanUploadToken`）。带 `-` 的标签（如 `v0.2.0-beta.1`）只发布预发行版，不上传 Mirror酱。

## 💬 反馈与致谢

提交 [Issue](https://github.com/Els00Qan/ok-sp/issues/new) 时，请附上版本号、分辨率、任务名和复现步骤。截图请先遮挡 UID、角色名和个人路径，避免上传完整日志与账号信息。

感谢 [ok-script](https://github.com/ok-oldking/ok-script) 的窗口采集支持、[sp-auto-coffee](https://github.com/Qian0318/sp-auto-coffee) 的咖啡工坊实现，以及 [OK-WW](https://github.com/ok-oldking/ok-wuthering-waves) 和 [OK-NTE](https://github.com/ok-oldking/ok-nte) 的界面及任务组织参考。详见[第三方组件说明](THIRD_PARTY.md)。
