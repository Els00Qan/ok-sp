"""Build update-only GitHub release notes from CHANGELOG.md.

The GitHub release body is also what PyAppify shows in the in-app update
dialog and what MirrorChyan mirrors as the release note. Keep it to the
changelog bullets for this tag; download and installation details live in
README.md and in the release assets.
"""
import argparse
import hashlib
from pathlib import Path
import re

TAG_PATTERN = r"v\d+\.\d+\.\d+(?:-[A-Za-z0-9][A-Za-z0-9.-]*)?"
MIRROR_URL = "https://mirrorchyan.com/zh/projects?rid=ok-sp"
MIRROR_FOOTER = (
    "\n---\n\n"
    "**GitHub 下载困难？** 新用户可前往 [Mirror酱发条雀下载页]("
    + MIRROR_URL
    + ") 高速下载（需要 Mirror酱 CDK；可在发条雀「设置 → 应用启动器」填写）。\n"
)


def filenames(tag):
    if not re.fullmatch(TAG_PATTERN, tag):
        raise ValueError(f"Unexpected tag: {tag!r}")
    version = tag[1:]
    return [
        f"ok-sp-win32-Standard-setup-{version}-http-update.exe",
        f"ok-sp-win32-Standard-setup-{version}.exe",
        f"ok-sp-win32-Standard-full-{tag}.zip",
        "ok-sp-win32-Standard-update.json",
    ]


def changes(tag, changelog):
    for section in re.split(r"(?m)^##\s+", changelog)[1:]:
        header, _, body = section.partition("\n")
        if re.fullmatch(rf"(?:(?:OK-SP|发条雀(?:\s*·\s*SilverPinion)?|SilverPinion)\s+)?{re.escape(tag)}(?:\s+.*)?", header):
            return "\n".join(line for line in body.splitlines() if line.startswith("- "))
    return ""


def render(repo, tag, assets, changelog):
    """Return the release announcement: only this version's changelog bullets."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Expected owner/repository")
    missing = set(filenames(tag)).difference(assets)
    if missing:
        raise ValueError("Missing release files: " + ", ".join(sorted(missing)))
    notes = changes(tag, changelog).strip()
    if not notes:
        raise ValueError(f"No changelog notes for {tag}")
    return notes + "\n" + MIRROR_FOOTER


def write_checksums(assets, tag):
    """Publish the final binaries' hashes separately from in-app update notes."""
    lines = []
    for name in filenames(tag):
        path = assets / name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or empty release file: {name}")
        digest = hashlib.sha256()
        with path.open("rb") as binary:
            for block in iter(lambda: binary.read(1024 * 1024), b""):
                digest.update(block)
        lines.append(f"{digest.hexdigest()}  {name}\n")
    report = assets / "SHA256SUMS.txt"
    report.write_text("".join(lines), encoding="ascii", newline="\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    names = {f.name for f in args.assets.iterdir() if f.is_file() and f.stat().st_size}
    notes = render(args.repo, args.tag, names, Path("CHANGELOG.md").read_text(encoding="utf-8-sig"))
    write_checksums(args.assets, args.tag)
    args.output.write_text(notes, encoding="utf-8", newline="\n")
