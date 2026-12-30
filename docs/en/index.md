<a id="install-and-set-up-ok-sp"></a>

# Install and set up SilverPinion

**Silver Palace Automation Assistant** · Windows x64 · [简体中文](../zh-CN/index.md)

*Wind it up. Clock out, Detective.*

SilverPinion (发条雀) is the new name for OK-SP starting with `v1.0.0`. The executable, settings folders, update channels and OK-Manager task IDs stay the same. The assistant reads the game window locally and offers an English or Simplified Chinese interface. Check the [release history](https://github.com/Els00Qan/ok-sp/blob/main/CHANGELOG.md) for version details.

> **Account risk** · SilverPinion is a community project with no official affiliation. Silver Palace prohibits third-party automation and simulated input. Foreground and background use can both lead to account restrictions or a ban. Follow the game rules and avoid automated play. Recognition errors can trigger unintended clicks or spend resources. Press the start/stop key (default **F8**) to stop a running task.

## Choose a package

Open the [latest stable release](https://github.com/Els00Qan/ok-sp/releases/latest) and choose one file under **Assets** by its filename ending. All three packages include Python and the standalone PyAppify launcher.

| Use case | Filename ending | Updates |
| --- | --- | --- |
| First install | `*-setup-VERSION.exe` | The full installer uses Git and pip. |
| In-app updates | `*-http-update.exe` | The HTTP installer uses GitHub or MirrorChyan. |
| Portable use or OK-Manager | `*-full-vVERSION.zip` | The portable edition uses GitHub or MirrorChyan. |

The stable HTTP installer is also available as `ok-sp-vVERSION.exe` on [Baidu](https://pan.baidu.com/s/1bZzuUSgGQz5lQwk7iECnAQ?pwd=xy6b) (code `xy6b`) and [Quark](https://pan.quark.cn/s/0c71b7b00bda). [MirrorChyan](https://mirrorchyan.com/zh/projects?rid=ok-sp) requires a CD key.

**Verify the mirrored installer.** Download `SHA256SUMS.txt` for the same version from [GitHub Releases](https://github.com/Els00Qan/ok-sp/releases). In PowerShell, open your download folder and replace the example filename with your own. Compare the result with the `-http-update.exe` line in the list. If the hashes differ, do not run the file. For older versions without a checksum list, download directly from GitHub.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath '.\ok-sp-vVERSION.exe'
```

Exit the assistant before installing or updating. Run the installer or extract the entire ZIP into a writable folder and open the `ok-sp` subfolder. Open `ok-sp.exe`, check its location before granting Windows permissions, then click **启动应用** (Launch App). Set the official game launcher separately under **Settings → Game Launcher**.

The launcher's **Auto Start** opens the assistant. Recent HTTP and portable packages also let you choose a version in the launcher and confirm the change in SilverPinion. To open the game alongside SilverPinion, enable **Launch the game with the assistant** in **Settings → Game Launcher**. By default, tasks launch the game when needed. Daily Tasks has a separate launch option.

## Check the window preview

1. Choose **English** or **简体中文** under **Settings → Software → Language**. For the global client, open **Settings → Game Launcher → Server Settings** and select the appropriate client. Sign in, complete verification and choose a server yourself.
2. Use the default key bindings and windowed mode at 1280 × 720 or larger. Recent builds resize a regular game window to 16∶9 by default. Your desktop resolution stays the same. You can turn this off under **Settings → Game Launcher**. Go to **Capture → Recognize Once** and check the controls at both edges of the preview. Keep the game window visible or in the background.
3. Click a task name to review its settings. Start manual tasks from their own pages. With the assistant or game in the foreground, press the start/stop shortcut to run enabled triggers. Press it again to stop. The default is **F8**, and **Key Bindings → Start / Stop Assistant** lets you choose any available key from F1 to F12. **Esc** stays assigned to the game.

**Appearance.** Under **Settings → Software**, **Liquid Glass** is on by default and includes a frosted backdrop and animated switches. If Windows transparency is off or unavailable, a gradient replaces the backdrop. Turn off **Liquid Glass** to return to the classic interface. Both styles support **Dark**, **Light** and **Follow System** under **Theme**.

Click a switch or drag it and release to change its setting. To cancel, drag back, release outside the switch, or press **Esc**. [Preview the switch animation](../images/switch.webp).

## Daily tasks and spending limits

**Spend Energy by Budget** starts off and remembers your last choice. New setups use available Energy and keep 0 by default. Each regular reward costs 30 Energy and a weekly reward costs 60. Training stops when you cannot afford another claim. The assistant never buys or refills Energy. Set an Energy Reserve or turn off **Use Available Energy** to use a fixed cap. Older settings keep their original cap.

Select **Daily Tasks → Category → Training Goals** to read missing materials from the game. Weekly stages with claims remaining come first. Gathering and open-world enemies are skipped. Turn off the in-game option to edit manual goals.

**Manual daily tasks start with both activity options enabled.** To collect free daily rewards only, turn off **Spend Energy by Budget**, **Use Coffeehouse for Activity** and **Use Green Item for Activity**. The two activity options can use up to 30 Leisure points and one green item independently of the Training budget.

Coffeehouse remembers your manual **Claim Rewards** choice and reserve after restarting. Claiming is off on first use. A zero-budget Manager run or a queue without spending authorization cannot claim silver.

![Daily Tasks, showing the Energy budget and reward settings](../images/daily-en.png)

## Scheduled tasks and rewards

Open **Scheduled Tasks**, add tasks in the desired order and select **Save Plan**, then **Run Saved Queue**. The queue disables spending by default.

In the new version, the first task determines whether to launch the game. If **Daily Tasks** comes first, enable **Launch & Enter Game** in that task. If you start with Coffee, Scarlet Gambit or Hilbert's Hotel, use **Settings → Game Launcher → Launch the game when a task starts**. Confirm the official launcher path first.

Disabling the schedule keeps unfinished tasks in the queue. If OK-Manager reports an unfinished run, open the same installation of SilverPinion and scroll down to **Scheduled Tasks → Run & Recovery**. Check pending charges in **Resources & Ledger** before you resume or skip a task. From v0.2.29, you can jump to these sections from the top of the page.

- **Skip coffee rewards on handoff** and **Skip Scarlet Gambit defeat rewards** are off by default. The queue pauses to preserve those rewards. If you enable either option, the current task must have no reward budget and no Leisure spent. Coffee requires an immediate handoff after the final round. A pause, cooldown or restart keeps the coffee reward for manual review. Scarlet Gambit requires a confirmed loss from this attempt. Both options require a next task. Skipped rewards are lost permanently.
- **Auto-Retry on Loss** and **Claim Rewards** in Scarlet Gambit work independently. To keep the reward after the first defeat, turn both off and leave the handoff option off. In-game shop purchases use separate clues, outside the reward budget.

## Hotel and combat

**Hilbert's Hotel** defaults to **Full run**, which can resume an existing stay. **First room weekly run** and **Elite run** only work with a new stay started by the current task. Both skip Energy chests. Use **Full run** for an existing save.

Hotel auto combat always uses **Casual Mode** under **Settings → Combat → Gameplay Mode**. Standalone combat and manually started Training also support **Auto Rotation (Beta)** and **Combo scripts (beta)**. Disable the game's simplified combat setting first. Auto Rotation supports all 21 characters in any slot and keeps three team presets. After identifying the party, it chooses attacks and switches based on each character’s skills, visible resources and buffs. Combo scripts follow your selected local sequence. Enabled parries and dodges take priority over the next move.

**Rotation workshop.** Open **Combo scripts → Rotation workshop**. Choose one of three local templates, adjust the order of the four characters, review the actions and select **Save as new and use**. Search saved scripts by name, character or ID. **Copy rotation JSON** copies the current preview to the clipboard without uploading it.

## Settings and updates

Select **About → Check Updates**. Startup checks look for stable releases by default. **Include Pre-releases** applies to a single manual check. If you select a launcher update mode that includes pre-releases, startup checks include them too. Use the native launcher to manage versions in the full installer. For HTTP and portable editions, go to **Settings → App Launcher → Version Management** to choose a source, enter a MirrorChyan CD key or configure a proxy for GitHub updates. This proxy leaves game and MirrorChyan traffic unchanged.

## Global client and English screens

**Use Simplified Chinese in the game for full daily runs, hotel stays and minigames.** SilverPinion can read the English menu, some story prompts and City Roaming tasks, all five Detective’s Gauntlets categories, the Combat Training map and both Case Review detail pages. English combat, reward and settlement screens still need end-to-end testing.

SilverPinion reads **Agenda → Detective’s Gauntlets → Training Target**. The numbers show how many more materials you need. The assistant skips gathering and overworld enemies and prioritizes weekly stages with reward chances left. It checks stock separately in **Inventory → Enhancement Materials**. An unreadable quantity stays unknown.

City Property shows a countdown after you collect revenue. In **Truthfinder’s Warrant**, the assistant checks **Records** and **Journal** separately. The **Collect All** button is next to **View Vision of Truth**.

The [FAQ](faq.md) covers rollback, weekly hotel limits, child sessions, OK-Manager and interrupted tasks.

[User guide in Chinese](https://github.com/Els00Qan/ok-sp/blob/main/使用说明.md) · [Advanced guide in Chinese](https://github.com/Els00Qan/ok-sp/blob/main/进阶使用说明.md) · [Combo scripts in Chinese](https://github.com/Els00Qan/ok-sp/blob/main/自动合轴说明.md) · [Release history](https://github.com/Els00Qan/ok-sp/blob/main/CHANGELOG.md) · [QQ feedback group 837651926](https://qm.qq.com/q/58wjnODNQI) · [Report an issue](https://github.com/Els00Qan/ok-sp/issues/new)
