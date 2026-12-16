"""Build the local Windows x64 Standard bundle using the runtime running this script."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys

ROOT=Path(__file__).resolve().parent
PY=Path(sys.executable).parent
REPO=PY.parent/'repo'
DIST=ROOT/'dist'
ARCHIVE=DIST/'OK-SP-Standard-win64.zip'
FILES="""app.py updater.py update_ui.py dashboard.py panel_kit.py task_view.py actions.py affairs.py coffee.py
combat.py hotel.py hotel_route.py hotel_route.npz entry.py daily.py daily_vision.py daily_hud.npz quest.py race.py race_vision.py screen.py simple_combat.py
vine.py vine_route.py vine_rules.py vine_vision.py vision.py worker.py
affairs_hud.npz anchors.npz branch.npz bridge.npz cathedral.npz combat_hud.npz
combat_model.json finance.npz hotel_hud.npz quest_hud.npz race_hud.npz
red_model.json simple_hud.npz tutorial_hud.npz vine_hud.npz""".split()
PACKAGES=set("""PIL PySide6 cv2 darkdetect numpy numpy.libs onnxocr openvino
openvino_telemetry packaging psutil pyclipper pythoncom.py pythonwin
pywin32.pth pywin32_system32 qfluentwidgets qframelesswindow shapely shapely.libs
shiboken6 win32 win32com win32comext typing_extensions.py six.py""".split())
METADATA=set("""pillow pyside6_essentials opencv_python darkdetect numpy onnxocr_ppocrv5
openvino openvino_telemetry packaging psutil pyclipper pywin32 pyside6_fluent_widgets
pysidesix_frameless_window shapely shiboken6 typing_extensions six""".split())


def runtime_file(rel):
    if len(rel.parts)==1:
        return rel.suffix in {'.dll','.exe'} or rel.name=='LICENSE.txt'
    if rel.parts[0]=='DLLs':
        return rel.suffix in {'.dll','.pyd'}
    if rel.parts[0]!='Lib':
        return False
    if rel.parts[1]!='site-packages':
        return rel.suffix=='.py' and rel.parts[1] not in {'test','idlelib','ensurepip','tkinter'}
    pkg=rel.parts[2]
    if pkg.endswith('.dist-info'):
        return pkg.split('-')[0] in METADATA and rel.name not in {'direct_url.json','RECORD'}
    if rel.name.startswith('opencv_videoio_ffmpeg'):
        return False
    if pkg not in PACKAGES or rel.suffix in {'.exe','.bat','.cmd','.lib','.h','.hpp','.chm','.pdb','.pyi'}:
        return False
    if pkg=='openvino' and 'libs' in rel.parts:
        return rel.name in {'openvino.dll','openvino_intel_cpu_plugin.dll','openvino_onnx_frontend.dll',
                            'openvino_ir_frontend.dll','openvino_auto_plugin.dll'} or rel.name.startswith('tbb')
    if pkg=='PySide6':
        if rel.name.startswith('Qt'):
            return rel.stem.removeprefix('Qt').removeprefix('6') in {
                'Core','Gui','Widgets','Xml','Svg','SvgWidgets','Network','OpenGL','Test'}
        if len(rel.parts)>4:
            return rel.parts[3] in ('plugins','support','translations')
    return True


def include_tree(z,base,prefix,allow):
    for src in sorted(base.rglob('*')):
        rel=src.relative_to(base)
        if any(s.lower() in ('__pycache__','.git','tests','test','examples','demos') for s in rel.parts):
            continue
        if src.suffix in {'.pyo','.pyc','.log'} or not src.is_file() or not allow(rel):
            continue
        z.write(src,'ok-sp/data/'+prefix+rel.as_posix())


def compile_launcher():
    import os
    import subprocess
    csc=Path(os.environ['SystemRoot'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    if not csc.is_file():
        raise RuntimeError('需要本机 Windows .NET Framework 4 编译器')
    build_dir=ROOT/'runtime'/'launcher'
    build_dir.mkdir(exist_ok=True,parents=True)
    exe=build_dir/'ok-sp.exe'
    ico=ROOT/'icons/ok-sp.ico'
    if not ico.is_file():
        raise FileNotFoundError(ico)
    subprocess.run([str(csc),'/nologo','/target:winexe','/platform:x64','/optimize+',
                    '/codepage:65001','/reference:System.Windows.Forms.dll',
                    '/win32icon:'+str(ico),'/out:'+str(exe),str(ROOT/'launcher.cs')],check=True)
    return exe,ico


def build(archive=ARCHIVE):
    if not (REPO/'ok/device/capture_methods/windows_graphics.py').exists():
        raise RuntimeError('请使用已解压的 OK-SP 标准版 Python 运行环境打包')
    archive.parent.mkdir(exist_ok=True,parents=True)
    exe,ico=compile_launcher()
    stage=archive.with_suffix('.tmp')
    with ZipFile(stage,'w',ZIP_DEFLATED,compresslevel=4) as z:
        for subdir in ('cache','logs','data/config'):
            z.mkdir('ok-sp/'+subdir+'/')
        z.write(exe,'ok-sp/ok-sp.exe')
        app='ok-sp/data/app/'
        z.write(ico,app+'ok-sp.ico')
        for file in FILES:
            z.write(ROOT/file,app+file)
        z.write(ROOT/'使用说明.md',app+'使用说明.md')
        for extra in ('THIRD_PARTY.md','ok-script-LICENSE.txt'):
            z.write(ROOT/extra,app+extra)
        include_tree(z,ROOT/'spcoffee','app/spcoffee/',lambda r:r.suffix in {'.png','.py','.md','.json'} or r.name=='LICENSE')
        include_tree(z,REPO/'ok','repo/ok/',lambda r:r.suffix=='.py' and (len(r.parts)==1 or
                     r.parts[0] in {'device','core','util','rotypes','capture','task','feature'}))
        include_tree(z,PY,'python/',runtime_file)
        stats=z.infolist()
        print(len(stats),'files',round(sum(i.file_size for i in stats)/2**20,1),'MiB extracted')
    with ZipFile(stage) as check:
        roots={name.split('/')[1] for name in check.namelist()}
        if roots!={'cache','data','logs','ok-sp.exe'} or check.testzip() is not None:
            raise RuntimeError('压缩包校验失败，未覆盖旧包')
    stage.replace(archive)
    print(archive,round(archive.stat().st_size/2**20,1),'MiB zipped')


if __name__=='__main__':
    build()
