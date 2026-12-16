"""Standard portable updates. Keep this module usable under python -I -S."""
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, HTTPRedirectHandler, build_opener
from zipfile import ZipFile

VERSION = "v0.1.3"
PROJECT = "Els00Qan/ok-sp"
LATEST = f"https://api.github.com/repos/{PROJECT}/releases/latest"
RELEASES = f"https://github.com/{PROJECT}/releases"
PACKAGE = "OK-SP-Standard-win64.zip"
COMPONENTS = ("ok-sp.exe", "data/app", "data/repo", "data/python")
REQUIRED = {"ok-sp.exe", "data/app/app.py", "data/app/updater.py",
            "data/python/pythonw.exe", "data/repo/ok/device/capture_methods/windows_graphics.py"}


@dataclass(frozen=True)
class Release:
    tag: str
    size: int
    digest: str
    notes: str

    @property
    def url(self):
        return f"{RELEASES}/download/{self.tag}/{PACKAGE}"


def version(tag):
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]{1,6}(\.[0-9]{1,6}){2}", tag):
        raise ValueError("版本号格式不符")
    return tuple(map(int, tag[1:].split(".")))


def parse_release(data, current=VERSION):
    tag = data["tag_name"]
    if data["draft"] or data["prerelease"] or version(tag) <= version(current):
        return None
    assets = [a for a in data["assets"] if a["name"] == PACKAGE and a["state"] == "uploaded"]
    if len(assets) != 1:
        raise ValueError("新版标准版便携包尚未就绪")
    asset = assets[0]
    digest = asset.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("GitHub 未提供有效的 SHA-256 校验值")
    notes = (data.get("body") or "").replace("\r\n", "\n")
    release = Release(tag, asset["size"], digest[7:], notes[:700])
    if asset["browser_download_url"] != release.url or not 0 < release.size <= 512 * 2**20:
        raise ValueError("更新包来源或大小异常")
    return release


class GithubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or parsed.netloc not in {
            "github.com", "api.github.com", "release-assets.githubusercontent.com",
            "objects.githubusercontent.com"
        }:
            raise ValueError("下载重定向来源异常")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url, timeout):
    req = Request(url, headers={"User-Agent": f"OK-SP-Standard/{VERSION}"})
    return build_opener(GithubRedirect()).open(req, timeout=timeout)


def latest():
    with request(LATEST, 5) as response:
        return parse_release(json.loads(response.read(2**20)))


def download(release, output, progress):
    checksum = hashlib.sha256()
    total = 0
    last_report = None
    with request(release.url, 12) as response, output.open("xb") as file:
        # read1 reports even small arrivals, so a slow but active link stays alive.
        read = getattr(response, "read1", response.read)
        while chunk := read(128 * 1024):
            total += len(chunk)
            if total > release.size:
                raise ValueError("更新包超出标注大小")
            file.write(chunk)
            checksum.update(chunk)
            now = time.monotonic()
            if last_report is None or now - last_report >= 0.15 or total == release.size:
                progress(total * 100 // release.size)
                last_report = now
    if total != release.size or checksum.hexdigest() != release.digest:
        raise ValueError("下载不完整或 SHA-256 不匹配，已取消更新")


def unpack(archive, stage, tag):
    with ZipFile(archive) as z:
        files = z.infolist()
        if len(files) > 30000 or sum(f.file_size for f in files) > 2**31:
            raise ValueError("更新包解压大小异常")
        seen = set()
        for f in files:
            if f.filename in ("ok-sp/data/config/", "ok-sp/cache/", "ok-sp/logs/"):
                continue
            root, _, rel = f.filename.partition("/")
            parts = rel.split("/")
            if (root != "ok-sp" or not (rel == "ok-sp.exe" or "/".join(parts[:2]) in COMPONENTS[1:])
                    or any(not part or part.rstrip(" .") != part or PureWindowsPath(part).is_reserved()
                           or re.search(r'[\\:*?"<>|\x00-\x1f]', part) for part in parts)
                    or stat.S_ISLNK(f.external_attr >> 16) or rel.lower() in seen):
                raise ValueError("更新包目录不符合标准版格式")
            seen.add(rel.lower())
        if not REQUIRED.issubset(seen):
            raise ValueError("更新包不完整")
        if f'VERSION = "{tag}"'.encode() not in z.read("ok-sp/data/app/updater.py").splitlines():
            raise ValueError("更新包与发布版本不符")
        z.extractall(stage)


def new_stage(home):
    cache = home / "cache"
    if cache.resolve().parent != home.resolve() or (home / "data").resolve().parent != home.resolve():
        raise ValueError("请在普通便携目录中更新")
    return Path(tempfile.mkdtemp(prefix="upgrade-", dir=cache))


def prepare_files(stage, release, progress):
    home = stage.parent.parent
    archive = stage / PACKAGE
    download(release, archive, progress)
    progress(None)  # The network transfer and SHA-256 check are complete.
    unpack(archive, stage, release.tag)
    archive.unlink()
    # Run from a private copy of the installed stdlib. Windows locks loaded DLLs.
    shutil.copytree(home / "data/python", stage / "runner",
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__"))
    shutil.copyfile(Path(__file__), stage / "apply.py")


def worker(args):
    """Only fetch and stage files. The GUI owns cancellation and the install decision."""
    def send(**message):
        print(json.dumps(message, ensure_ascii=True), flush=True)

    try:
        if args == ["--check"]:
            release = latest()
            send(release=asdict(release) if release else None)
        elif len(args) == 4 and args[0] == "--prepare":
            _, tag, size, digest = args
            stage = Path.cwd()
            if (stage.parent.name != "cache" or not stage.name.startswith("upgrade-")
                    or any(stage.iterdir()) or version(tag) <= version(VERSION)
                    or not 0 < int(size) <= 512 * 2**20 or not re.fullmatch("[0-9a-f]{64}", digest)):
                raise ValueError("无效的更新目录或版本信息")
            prepare_files(stage, Release(tag, int(size), digest, ""), lambda n: send(progress=n))
            send(ready=True)
        else:
            raise ValueError("无效的更新请求")
        return 0
    except HTTPError as e:
        send(error=f"GitHub 返回 {e.code}，请稍后重试。")
    except (URLError, TimeoutError, ConnectionError):
        send(error="无法连接 GitHub 或下载中断，请稍后重试。")
    except Exception as e:
        send(error=str(e) or "更新失败，请稍后重试。")
    return 1


def start_helper(stage):
    subprocess.Popen([stage / "runner/pythonw.exe", "-I", "-S", "-B", stage / "apply.py",
                      "--apply", str(os.getpid())], cwd=stage)


def wait_for_exit(pid):
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:  # already exited
            return
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(ctypes.c_void_p(handle), 30000) != 0:
            raise TimeoutError("旧助手未退出")
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def self_test(home):
    subprocess.run([home / "ok-sp.exe", "--self-test"], cwd=home, check=True, timeout=90)


def swap(home, stage, check=self_test):
    backup = stage / "previous"
    (backup / "data").mkdir(parents=True)
    undo = []
    try:
        for name in COMPONENTS:
            target = home / name
            old = backup / name
            new = stage / "ok-sp" / name
            # The original launcher exits just after its Python process.
            for attempt in range(51):
                try:
                    target.rename(old)
                    break
                except PermissionError:
                    if attempt == 50:
                        raise
                    time.sleep(0.1)
            undo.append((old, target))
            new.rename(target)
            undo.append((target, new))
        check(home)
    except Exception:
        for src, dst in reversed(undo):
            src.rename(dst)
        raise


def apply(stage, pid):
    import ctypes
    if (stage.parent.name != "cache" or not stage.name.startswith("upgrade-")
            or not (stage / "ok-sp/ok-sp.exe").is_file()):
        raise ValueError("无效的更新目录")
    home = stage.parent.parent
    log = home / "logs/update.log"
    try:
        wait_for_exit(pid)
        swap(home, stage)
    except Exception:
        with log.open("a", encoding="utf-8") as out:
            traceback.print_exc(file=out)
        ctypes.windll.user32.MessageBoxW(None, "安装失败，请查看 logs/update.log。\n备份位置 " +
                                        str(stage / "previous"), "OK-SP", 0x10)
        return 1
    with log.open("a", encoding="utf-8") as out:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), "升级成功，旧版备份", stage / "previous", file=out)
    subprocess.Popen([home / "ok-sp.exe"], cwd=home)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--apply":
        sys.exit(apply(Path(__file__).resolve().parent, int(sys.argv[2])))
    sys.exit(worker(sys.argv[1:]))
