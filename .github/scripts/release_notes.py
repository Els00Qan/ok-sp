"""Build GitHub release notes from the Windows Standard artifacts and tag."""
import argparse
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

import yaml

FILES = (
    ("ok-sp-win32-Standard-setup-{version}-http-update.exe",
     "**推荐初次安装。** 内置运行环境，支持 GitHub 更新，也可填写 CD-KEY 使用 Mirror 酱。",
     "**Recommended.** Includes the runtime. Update via GitHub or use MirrorChyan with a CD-KEY."),
    ("ok-sp-win32-Standard-setup-{version}.exe",
     "完整安装包。带 PyAppify 启动器，使用 Git 和 pip 更新。",
     "Full installer with the PyAppify launcher. Updates via Git and pip."),
    ("ok-sp-win32-Standard-full-{tag}.zip",
     "便携版。完整解压后运行 `ok-sp/ok-sp.exe`，支持 GitHub 和 Mirror 酱更新。",
     "Portable. Extract the entire archive and run `ok-sp/ok-sp.exe`. Supports GitHub and MirrorChyan updates."),
    ("ok-sp-win32-Standard-update.json",
     "助手自动读取的更新清单，无需手动下载。",
     "Update manifest. The app reads it automatically."),
)


def filenames(tag):
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:-[A-Za-z0-9][A-Za-z0-9.-]*)?", tag):
        raise ValueError(f"Unexpected tag: {tag!r}")
    return [pattern.format(tag=tag, version=tag[1:]) for pattern, *_ in FILES]


def changes(tag, changelog):
    for section in re.split(r"(?m)^##\s+", changelog)[1:]:
        header, _, body = section.partition("\n")
        if re.fullmatch(rf"(?:OK-SP\s+)?{re.escape(tag)}(?:\s+.*)?", header):
            return "\n".join(line for line in body.splitlines() if line.startswith("- "))
    return ""


def netdisk_links():
    path = Path(__file__).resolve().parents[2] / "netdisk.yml"
    mirrors = yaml.safe_load(path.read_text(encoding="utf-8"))["mirrors"]
    links = []
    for mirror in mirrors:
        url = mirror["url"]
        link = f"[{mirror['label']}]({url})"
        codes = parse_qs(urlsplit(url).query).get("pwd")
        if codes:
            link += f" (提取码 / Access code `{codes[0]}`)"
        links.append(link)
    return " · ".join(links)


def render(repo, tag, assets, changelog):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Expected owner/repository")
    names = filenames(tag)
    missing = set(names).difference(assets)
    if missing:
        raise ValueError("Missing release files: " + ", ".join(sorted(missing)))
    root = f"https://github.com/{repo}"
    download = f"{root}/releases/download/{tag}"
    manager = "https://github.com/ok-oldking/ok-manager"
    manager_help = manager + "/blob/main/docs/getting-started.md#添加自定义脚本"
    sections = [
        "## OK-SP · 白银之城助手 · Windows x64",
        "**首次安装推荐 HTTP 安装包**，想直接解压运行可以选便携版。三个版本任选其一。游戏界面请使用简体中文。",
        "**Start with the HTTP installer** or choose the portable ZIP. Choose just one package. The game UI must be in Simplified Chinese.",
        "### 使用 OK-Manager 启动 / Launch with OK-Manager",
        f"已有 [OK 脚本管家]({manager}/releases/latest) 的用户可先解压下方便携包，再打开「项目管理 → 添加项目 → [自定义脚本]({manager_help})」并选择 `ok-sp/ok-sp.exe`。这个入口只打开助手，任务和更新仍在 OK-SP 内操作。",
        f"To use [OK-Manager]({manager}/releases/latest), extract the portable ZIP and add `ok-sp/ok-sp.exe` as a custom script. This opens the assistant. Start tasks and manage updates in OK-SP.",
    ]
    for column, title, header in (
        (1, "下载哪个文件", "文件 | 说明"),
        (2, "Which file to download", "File | Description"),
    ):
        table = [f"| {header} |", "| --- | --- |"]
        for name, row in zip(names, FILES):
            filename = f"`{name}`"
            if not name.endswith(".json"):
                filename = f"[{filename}]({download}/{name})"
            table.append(f"| {filename} | {row[column]} |")
        sections.extend([f"### {title}", "\n".join(table)])

    if "-" not in tag:
        sections.append("### 其他下载方式 / Alternative downloads")
        sections.append("正式版 HTTP 安装包（免费下载） / Free mirrors for the stable HTTP installer")
        sections.append(netdisk_links())
        sections.append("[Mirror 酱下载 / MirrorChyan](https://mirrorchyan.com/zh/projects?rid=ok-sp&source=ok-sp-release) · 需 CD-KEY / CD-KEY required")
    sections.append("### 更新说明 / Changes")
    notes = changes(tag, changelog)
    if notes:
        sections.append(notes)
    sections.append(f"[完整更新记录 / Changelog]({root}/blob/{tag}/CHANGELOG.md) · [使用说明 / Guide]({root}/blob/{tag}/使用说明.md)")
    sections.append("> **风险提示**  游戏规则禁止第三方辅助和模拟操作，使用可能导致账号受限或封禁。\n>\n> **Account risk**  The game prohibits third-party automation and simulated input. Using them may lead to account restrictions or bans.")
    return "\n\n".join(sections) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    names = {f.name for f in args.assets.iterdir() if f.is_file() and f.stat().st_size}
    notes = render(args.repo, args.tag, names, Path("CHANGELOG.md").read_text(encoding="utf-8-sig"))
    args.output.write_text(notes, encoding="utf-8", newline="\n")
