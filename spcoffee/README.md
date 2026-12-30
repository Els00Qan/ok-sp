# sp-auto-coffee

**白银之城咖啡工坊自动化**

一个基于屏幕视觉识别的 Windows 自动化脚本，用于自动完成咖啡工坊玩法中的咖啡豆、杯型、配料、火候和牛奶打发流程。

> [!WARNING]
> 本项目是非官方的第三方自动化工具，与游戏开发商、发行商及任何官方平台无关。使用自动化可能违反游戏服务条款，并可能导致账号警告、限制、封禁或数据丢失。本项目仅供学习、技术研究与个人测试使用；使用前请阅读文末[免责声明](#免责声明)。

## 功能

- 启动时识别咖啡工坊菜单，支持日常营业与峰值营业两种「开始制作」按钮样式，不切换当前营业模式。
- 自动识别并循环处理 Step1 至 Step4：
  - Step1：咖啡豆与杯型；
  - Step2：基础配料、糖浆与雪顶；
  - Step3：按住 / 松开 Space 控制火候；
  - Step4：根据箭头与色块时机完成牛奶打发。
- Step1 会记录当前订单整行图标；Step2 从记录取目标，订单行尚未上移时也不会漏选。
- 只处理当前订单，不操作排队订单；结束后也不会自动领取奖励或重新挑战。

## 在 OK-SP 中使用

此目录是 OK-SP 内置的咖啡制作模块。独立项目的启动脚本、命令行入口和依赖文件不随这个副本分发。

1. 按[主程序说明](../使用说明.md)安装并运行 OK-SP。源码环境使用[仓库根目录的依赖清单](../requirements.txt)。
2. 在「任务」中选择「咖啡工坊」，核对营业模式、快速结算、领取奖励和保留值。单独启动日常营业时可选[自动推进首通](../使用说明.md#自动推进首通)。
3. 点击「开始制作」。运行时可按助手启停键中断，默认是 `F8`。中断后先核对游戏里的订单和结算页。

## 目录和职责

- [coffee_bot.py](coffee_bot.py) 识别制作步骤并控制制作流程。
- [game_window.py](game_window.py) 提供原模块的窗口辅助函数。
- [config.json](config.json) 和 [assets/signatures](assets/signatures/) 保存模板、阈值和坐标配置。
- [OK-SP 咖啡入口](../src/coffee.py) 管理采集、输入和任务重试。[营业和结算逻辑](../src/affairs.py) 处理开局、关卡、快速结算和领奖。
- [首通进度识别](../src/cafe_progress.py) 读取日常营业七张关卡卡片的解锁状态、星级和关名。

## 已知限制

- 游戏界面或缩放变化可能影响识别。当前实测只覆盖部分关卡和模式。
- 从配料步骤接手时，若缺少上一步的订单记录，会尝试读取当前第一行。订单行正在移动时可能需要重读。
- 制作模块本身不操作领奖。是否领取、跳过或继续下一局取决于 OK-SP 的任务设置及结算核对结果，详见[进阶使用说明](../进阶使用说明.md)。

## 免责声明

- 本项目是个人开发的开源项目，为**非官方**工具，未获得游戏开发商、发行商或任何官方平台的授权、认可或背书，也不代表其立场。
- 本项目仅用于学习、技术研究与个人自动化测试。请勿将其用于代练、商业代打、破坏游戏公平性、绕过游戏机制，或任何违反法律法规及游戏用户协议 / 服务条款的用途。
- 使用本项目可能导致游戏账号被警告、限制、封禁，或造成游戏数据丢失；使用本项目产生的一切风险由使用者自行承担。
- 游戏画面、角色、图标、UI、标识、截图等内容的版权及其他权利归原权利人所有。脚本使用的 UI 特征模板仅用于功能识别，不表示对其拥有任何权利；如权利人提出要求，相关内容会被移除。
- 本项目按“现状（AS IS）”提供，不作任何明示或默示担保，包括但不限于可用性、准确性、无错误、不侵权、适销性或特定用途适用性。
- 在任何情况下，作者或贡献者均不对因使用或无法使用本项目而产生的任何直接、间接、附带、特殊、惩罚性或后果性损害承担责任。
- 本目录的 [`LICENSE`](LICENSE)（MIT License）仅适用于 sp-auto-coffee 原创的代码和文档，不授予游戏截图、UI 素材、商标或其他第三方内容的任何使用权。
- 使用本项目或其任何部分，即表示你已阅读、理解并同意上述免责声明；如不同意，请勿使用或分发。

### English Disclaimer

This is an unofficial, fan-made automation project and is not affiliated with, endorsed by, or sponsored by the game's developer, publisher, or any official platform. It is intended for learning, technical research, and personal testing only. Using automation may violate the game's Terms of Service and may lead to account warnings, restrictions, bans, or data loss; you use this project entirely at your own risk. Game assets, screenshots, trademarks, and other third-party content remain the property of their respective owners. The software is provided "AS IS", without warranty of any kind. The MIT License applies only to the original source code and documentation in this repository and does not grant any rights to game assets or trademarks.

## License

[MIT License](LICENSE) © 2026 千
