"""Add the SilverPinion launcher to the pinned PyAppify build, before compilation."""
from pathlib import Path
import sys


def prepare(action_dir):
    entry = Path(action_dir) / "dist/index.js"
    source = entry.read_text(encoding="utf-8")
    build = "await exec.exec('pnpm', ['tauri', 'build', '--no-bundle'], { cwd: buildDir });"
    binary = "config.mainBinaryName = getMainBinaryName(appName);"
    cmd = "    if (admin) {\n        // Relaunch elevated via UAC"
    if any(source.count(hook) != 1 for hook in (build, binary, cmd)):
        raise RuntimeError("PyAppify action changed. Review the native launcher hooks.")
    # Brand the window before React loads, keeping the package and binary IDs intact.
    source = source.replace(binary, binary + "\n    config.app.windows[0].title = '发条雀 · SilverPinion';")
    # Keep the upstream build, NSIS stamping and package manifests on one EXE.
    source = source.replace(build, """for (const name of ['icon.ico', 'icon.png']) {
                const original = fs.readFileSync(path.resolve('icons', name));
                const embedded = fs.readFileSync(path.join(buildDir, 'src-tauri', 'icons', name));
                if (!original.length || !original.equals(embedded)) {
                    throw new Error('SilverPinion launcher icon mismatch: ' + name);
                }
            }
            await exec.exec('git', ['-C', buildDir, 'apply',
                path.resolve('.github/scripts/pyappify-windows.patch')]);
            """ + build)
    # A CMD launched by a person follows the same route as the desktop shortcut.
    # The original argument and elevation handling stays in place for scheduled tasks.
    source = source.replace(cmd, """    lines.push(
        'if "%~1"=="" if exist "%~dp0ok-sp.exe" (',
        '    start "" "%~dp0ok-sp.exe"',
        '    exit /b 0',
        ')',
    );
""" + cmd)
    entry.write_bytes(source.encode("utf-8"))


if __name__ == "__main__":
    prepare(sys.argv[1])
