"""Launcher and game-body locations are separate; custom launcher folders work."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import entry


class Proc:
    def __init__(self,name,exe):
        self.info={'name':name,'exe':exe}
    def name(self):return self.info['name']
    def exe(self):return self.info['exe']


class LauncherPaths(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.root=self.tmp/'示例 游戏'/'SilverPalaceLauncherCN'
        self.exe=self.root/'Launcher.exe'
        self.versioned=self.root/'1.0'/'SilverPalaceLauncherCN.exe'
        for path in (self.exe,self.versioned):
            path.parent.mkdir(parents=True,exist_ok=True)
            path.touch()
        self.custom=self.tmp/'自定义启动器'
        self.custom_exe=self.custom/'Launcher.exe'
        self.custom.mkdir()
        self.custom_exe.touch()

    def test_custom_folder_launcher_with_official_metadata_is_valid(self):
        self.assertFalse(entry.official(str(self.custom_exe)))
        self.assertIn('SilverPalaceLauncherCN',entry.official_error(str(self.custom_exe)))
        with patch.object(entry,'official_identity',return_value=True):
            self.assertTrue(entry.official(str(self.custom_exe)))
            self.assertEqual(entry.official_error(str(self.custom_exe)),'')

    def test_versioned_launcher_exe_is_accepted_and_normalized(self):
        self.assertTrue(entry.official(str(self.versioned)))
        self.assertEqual(entry.launcher_entry(str(self.versioned)),str(self.exe))
        # No sibling game folder is required in either case.
        self.assertFalse((self.root/'Silver Palace').exists())

    def test_discover_finds_running_launcher_and_returns_root_stub(self):
        proc=Proc('SilverPalaceLauncherCN.exe',str(self.versioned))
        with patch.object(entry,'_shortcut_links',return_value=[]), \
             patch.object(entry.psutil,'process_iter',return_value=[proc]):
            self.assertEqual(entry.discover(),str(self.exe))

    def test_discover_accepts_custom_folder_shortcut(self):
        with patch.object(entry,'_shortcut_links',return_value=[Path('x.lnk')]), \
             patch.object(entry,'_shortcut_target',return_value=str(self.custom_exe)), \
             patch.object(entry,'official_identity',return_value=True), \
             patch.object(entry.psutil,'process_iter',return_value=[]):
            self.assertEqual(entry.discover(),str(self.custom_exe))

    def test_launcher_window_does_not_require_same_folder_as_selected_path(self):
        selected=self.versioned
        proc=Proc('SilverPalaceLauncherCN.exe',str(self.tmp/'另一个安装'/'1.0'/'SilverPalaceLauncherCN.exe'))
        with patch.object(entry.w,'IsWindowVisible',return_value=True), \
             patch.object(entry.w,'GetWindowText',return_value='白银之城'), \
             patch.object(entry.win32process,'GetWindowThreadProcessId',return_value=(0,123)), \
             patch.object(entry.psutil,'Process',return_value=proc):
            self.assertTrue(entry.is_launcher(1,str(selected)))
        wrong=Proc('notepad.exe',str(self.exe))
        with patch.object(entry.w,'IsWindowVisible',return_value=True), \
             patch.object(entry.w,'GetWindowText',return_value='白银之城'), \
             patch.object(entry.win32process,'GetWindowThreadProcessId',return_value=(0,123)), \
             patch.object(entry.psutil,'Process',return_value=wrong):
            self.assertFalse(entry.is_launcher(1,str(selected)))


if __name__=='__main__':unittest.main()
