"""No real game, launcher, or desktop input is needed for these tests."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import psutil
import game_exit as ge


class ExitTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name).resolve()
        self.game=self.root/'Silver Palace'
        self.version=self.root/'1.2.8.2416'
        self.paths=[self.game/'SilverPalace/Binaries/Win64'/ge.GAME,
                    self.game/ge.BOOT,self.root/'Launcher.exe',
                    self.version/ge.LAUNCHER,self.version/ge.MONITOR,
                    self.root/'other/Launcher.exe',self.root/'other'/ge.BOOT,
                    self.root/'other/BootstrapPackagedGame.exe',
                    self.game/'unrelated.exe']
        self.client_web=self.game/'Engine/Binaries/Win64'/ge.WEB
        self.launcher_web=self.version/ge.WEB

    def _tree(self):
        """Model a single install without consulting the host process table."""
        procs=[]
        def spawn(path,parent=0,session=1):
            pid=100+len(procs)
            proc=Mock(pid=pid,info={'name':path.name},session=session)
            proc.exe.return_value=str(path)
            proc.create_time.return_value=float(pid)
            proc.ppid.return_value=parent
            proc.is_running.return_value=True
            def stop():proc.is_running.return_value=False
            proc.terminate.side_effect=stop
            procs.append(proc)
            return proc
        self.version.mkdir()
        self.paths[2].touch()
        self.paths[3].touch()
        game=spawn(self.paths[0])
        launcher=spawn(self.paths[3])
        self.enterContext(patch.object(psutil,'Process',return_value=game))
        self.enterContext(patch.object(psutil,'process_iter',side_effect=lambda attrs:reversed(procs)))
        self.enterContext(patch.object(psutil,'pid_exists',side_effect=lambda pid:
                                       any(p.pid==pid and p.is_running() for p in procs)))
        self.enterContext(patch.object(ge,'_session',side_effect=lambda p:p.session))
        self.enterContext(patch.object(ge,'_windows',return_value=[]))
        return game,launcher,spawn

    def test_web_children_need_matching_parent_age_path_and_session(self):
        game,launcher,spawn=self._tree()
        browser=spawn(self.client_web,game.pid)
        renderer=spawn(self.client_web,browser.pid)
        shared=spawn(self.launcher_web,launcher.pid)
        older=spawn(self.client_web,game.pid)
        older.create_time.return_value=game.create_time()-1
        unreadable=spawn(self.client_web,game.pid)
        unreadable.exe.side_effect=psutil.AccessDenied()
        others=[older,unreadable,spawn(self.client_web,game.pid,session=2),
                spawn(self.client_web,909),spawn(self.root/'other'/ge.WEB,game.pid),
                spawn(self.launcher_web,game.pid),spawn(self.client_web,launcher.pid),
                spawn(self.launcher_web,909),spawn(self.game/'unrelated.exe',game.pid)]
        targets=ge.snapshot(game.pid,None)
        self.assertEqual(targets.web.client,[browser,renderer])
        self.assertEqual(targets.web.launcher,[shared])
        late=spawn(self.client_web,game.pid)
        def close_launcher():
            launcher.is_running.return_value=False
            others.append(spawn(self.launcher_web,909))
            self.late_shared=spawn(self.launcher_web,launcher.pid)
        launcher.terminate.side_effect=close_launcher
        game.is_running.return_value=False
        self.assertEqual(ge.cleanup(targets,lambda _:False),'')
        for proc in (browser,renderer,shared,late,launcher,self.late_shared):
            proc.terminate.assert_called_once()
        for proc in others:proc.terminate.assert_not_called()

    def test_other_instance_keeps_launcher_and_its_own_web_children(self):
        game,launcher,spawn=self._tree()
        private=spawn(self.client_web,game.pid)
        shared=spawn(self.launcher_web,launcher.pid)
        other=spawn(self.paths[0])
        second=spawn(self.client_web,other.pid)
        targets=ge.snapshot(game.pid,None)
        game.is_running.return_value=False
        self.assertIn('共享',ge.cleanup(targets,lambda _:False))
        private.terminate.assert_called_once()
        for proc in (launcher,shared,other,second):proc.terminate.assert_not_called()

    def test_reused_parent_and_child_pids_are_not_followed(self):
        game,launcher,spawn=self._tree()
        old=spawn(self.client_web,game.pid)
        targets=ge.snapshot(game.pid,None)
        game.is_running.return_value=old.is_running.return_value=False
        parent=spawn(self.root/'unrelated.exe')
        parent.pid=game.pid
        new=spawn(self.client_web,parent.pid)
        replacement=spawn(self.client_web,parent.pid)
        replacement.pid=old.pid
        self.assertEqual(ge.cleanup(targets,lambda _:False),'')
        for proc in (game,old,parent,new,replacement):proc.terminate.assert_not_called()

    def test_cancellation_between_children_stops_all_subsequent_cleanup(self):
        game,launcher,spawn=self._tree()
        children=[spawn(self.client_web,game.pid) for _ in range(2)]
        targets=ge.snapshot(game.pid,None)
        game.is_running.return_value=False
        def cancel(_):return any(p.terminate.called for p in children)
        self.assertIn('取消',ge.cleanup(targets,cancel))
        self.assertEqual(sum(p.terminate.call_count for p in children),1)
        launcher.terminate.assert_not_called()

    def test_web_failure_reported_even_if_launcher_exits(self):
        game,launcher,spawn=self._tree()
        blocked=spawn(self.client_web,game.pid)
        blocked.terminate.side_effect=psutil.AccessDenied()
        sibling=spawn(self.client_web,game.pid)
        targets=ge.snapshot(game.pid,None)
        game.is_running.return_value=False
        self.assertIn(ge.WEB,ge.cleanup(targets,lambda _:False))
        sibling.terminate.assert_called_once()
        launcher.terminate.assert_called_once()

    def test_relaunch_during_tray_cleanup_preserves_remaining_helpers(self):
        game,launcher,spawn=self._tree()
        monitor=spawn(self.paths[4],launcher.pid)
        shared=spawn(self.launcher_web,launcher.pid)
        targets=ge.snapshot(game.pid,None)
        game.is_running.return_value=False
        def relaunch():
            monitor.is_running.return_value=False
            spawn(self.paths[0])
        monitor.terminate.side_effect=relaunch
        self.assertIn('重启',ge.cleanup(targets,lambda _:False))
        launcher.terminate.assert_not_called()
        shared.terminate.assert_not_called()

    def test_last_renderer_created_as_browser_exits(self):
        game,launcher,spawn=self._tree()
        browser=spawn(self.client_web,game.pid)
        launcher.is_running.return_value=False  # no launcher in this snapshot
        targets=ge.snapshot(game.pid,None)
        game.is_running.return_value=False
        renderers=[]
        def close_browser():
            renderers.append(spawn(self.client_web,browser.pid))
            browser.is_running.return_value=False
        browser.terminate.side_effect=close_browser
        self.assertEqual(ge.cleanup(targets,lambda _:False),'')
        self.assertEqual(len(renderers),1)
        renderers[0].terminate.assert_called_once()

    def test_game_finishes_during_last_check_does_not_skip_web_cleanup(self):
        game,launcher,spawn=self._tree()
        browser=spawn(self.client_web,game.pid)
        targets=ge.snapshot(game.pid,None)
        def already_gone():
            game.is_running.return_value=False
            raise psutil.NoSuchProcess(game.pid)
        game.terminate.side_effect=already_gone
        self.assertEqual(ge.cleanup(targets,lambda _:False),'')
        browser.terminate.assert_called_once()
        launcher.terminate.assert_called_once()

    def test_window_disappears_between_is_window_and_owner(self):
        identity=(51,88)
        expected=(*identity,1000.)
        targets=(Mock(),1,[])
        with (patch.object(ge,'is_game',return_value=True),
              patch.object(ge,'read_only',return_value=False),
              patch.object(ge,'game_identity',return_value=expected),
              patch.object(ge,'owner',side_effect=[identity,identity,ge.w.error(1400,'owner','gone')]),
              patch.object(ge,'snapshot',return_value=targets),
              patch.object(ge.w,'PostMessage') as post,
              patch.object(ge.w,'IsWindow',side_effect=[True,False]),
              patch.object(ge,'cleanup',return_value='') as cleanup):
            self.assertEqual(ge.close_client(51,identity,expected,None,lambda _:False,Mock()),'')
            post.assert_called_once_with(51,0x0010,0,0)
            cleanup.assert_called_once()

    def test_paths_and_session(self):
        self.version.mkdir()
        (self.version/ge.LAUNCHER).touch()
        self.paths[2].touch()
        procs=[]
        for pid,path in enumerate([*self.paths,self.paths[2]]):
            proc=Mock(pid=pid,info={'name':path.name})
            proc.exe.return_value=str(path)
            procs.append(proc)
        with (patch.object(psutil,'Process',return_value=procs[0]),
              patch.object(psutil,'process_iter',return_value=procs),
              patch.object(ge,'_session',side_effect=lambda p:int(p!=procs[-1]))):
            self.assertEqual(ge.snapshot(0,None)[2],procs[1:5])
            self.assertEqual(ge._launcher_root(None,self.version/ge.LAUNCHER),self.root)

    def test_global_cleanup_stays_under_client_installation(self):
        binary=self.version/ge.GLOBAL_LAUNCHER
        binary.parent.mkdir()
        binary.touch()
        self.paths[2].touch()
        game,helper,other=[Mock(pid=i) for i in range(3)]
        game.exe.return_value=str(self.paths[0])
        helper.exe.return_value=str(binary)
        other.exe.return_value=str(self.root/'other'/'1.2'/ge.LAUNCHER)
        with patch.object(psutil,'Process',return_value=game), \
             patch.object(ge,'_session',return_value=1), \
             patch.object(ge,'_clients',return_value=[helper,other]):
            self.assertEqual(ge.snapshot(0,None)[2],[helper])
            # Two channels sharing the same installation root cannot share cleanup.
            other_path=self.version/ge.LAUNCHER
            other_path.touch()
            other.exe.return_value=str(other_path)
            self.assertEqual(ge.snapshot(0,None)[2],[])
            self.assertEqual(ge.snapshot(0,binary)[2],[helper])

    def test_manager_rechecks_creation_time_and_f8_before_posting(self):
        original=(51,88,1000.)
        replacement=(51,88,2000.)
        for stop,identities,reason in ((True,[],'取消'),(False,[replacement],'窗口变化'),
                                      (False,[original,replacement],'窗口变化')):
            job=ge.ManagedExit(original,None)
            job.stop=Mock()
            job.stop.wait.return_value=False
            with (self.subTest(stop=stop,identities=identities),patch('actions.down',return_value=stop),
                  patch.object(ge,'game_identity',side_effect=identities),
                  patch.object(ge,'owner',return_value=original[:2]),patch.object(ge,'is_game',return_value=True),
                  patch.object(ge,'read_only',return_value=False),patch.object(ge,'w') as windows,
                  patch.object(ge,'snapshot',return_value=(Mock(),1,[])) as snapshot,
                  patch.object(ge,'cleanup') as cleanup):
                job.run()
                self.assertIn(reason,job.result)
                windows.PostMessage.assert_not_called()
                cleanup.assert_not_called()
                self.assertEqual(snapshot.call_count,int(len(identities)>1))

    def test_manager_waits_for_window_to_disappear_before_cleaning_helpers(self):
        original=(51,88,1000.)
        for remains in (True,False):
            job=ge.ManagedExit(original,None)
            job.stop=Mock()
            job.stop.wait.return_value=False
            with (self.subTest(remains=remains),patch('actions.down',return_value=False),
                  patch.object(ge,'game_identity',return_value=original),
                  patch.object(ge,'owner',return_value=original[:2]),patch.object(ge,'is_game',return_value=True),
                  patch.object(ge,'read_only',return_value=False),patch.object(ge,'w') as windows,
                  patch.object(ge,'snapshot',return_value=(Mock(),1,[])),
                  patch.object(ge,'cleanup',return_value='') as cleanup):
                windows.IsWindow.return_value=remains
                job.run()
                windows.PostMessage.assert_called_once_with(51,0x0010,0,0)
                self.assertEqual(bool(job.result),remains)
                self.assertEqual(cleanup.call_count,0 if remains else 1)

    def test_cancel_reopened_game_and_pid_reuse(self):
        game,helper=Mock(),Mock()
        targets=(game,1,[helper])
        game.is_running.return_value=False
        with (patch.object(ge,'_clients',return_value=[Mock()]) as clients,
              patch.object(ge,'_windows',return_value=[]) as windows):
            self.assertIn('取消',ge.cleanup(targets,lambda _:True))
            self.assertIn('共享',ge.cleanup(targets,lambda _:False))
            windows.assert_not_called()
            clients.side_effect=[[],[Mock()]]
            self.assertIn('重启',ge.cleanup(targets,lambda _:False))
            clients.side_effect=None
            clients.return_value=[]
            helper.is_running.return_value=False
            self.assertEqual(ge.cleanup(targets,lambda _:False),'')
            game.is_running.return_value=True
            windows.return_value=[123]
            self.assertIn('仍有窗口',ge.cleanup(targets,lambda _:False))
            game.terminate.assert_not_called()
            helper.terminate.assert_not_called()

    def test_tray_and_access_denied(self):
        game,blocked,tray=Mock(),Mock(info={'name':ge.MONITOR}),Mock()
        game.is_running.return_value=False
        blocked.terminate.side_effect=psutil.AccessDenied()
        with (patch.object(ge,'_clients',return_value=[]),
              patch.object(ge,'_windows',return_value=[123]),
              patch.object(ge.w,'PostMessage') as post):
            note=ge.cleanup((game,1,[blocked,tray]),lambda _:False)
            self.assertIn(ge.MONITOR,note)
            post.assert_called_once_with(123,0x0010,0,0)
            tray.terminate.assert_called_once()

    def test_game_natural_exit_after_six_seconds_succeeds_without_terminate(self):
        game,launcher,_=self._tree()
        targets=ge.snapshot(game.pid,None)
        ticks=0
        def running():
            nonlocal ticks
            ticks+=1
            return ticks<=80
        game.is_running.side_effect=running
        self.assertEqual(ge.cleanup(targets,lambda _:False),'')
        game.terminate.assert_not_called()
        launcher.terminate.assert_called_once()

    def test_game_exit_after_terminate_beyond_one_second_succeeds(self):
        game,launcher,_=self._tree()
        targets=ge.snapshot(game.pid,None)
        terminated=False
        after_ticks=0
        def slow_terminate():
            nonlocal terminated
            terminated=True
        def running():
            nonlocal after_ticks
            if not terminated:return True
            after_ticks+=1
            return after_ticks<=25
        game.terminate.side_effect=slow_terminate
        game.is_running.side_effect=running
        self.assertEqual(ge.cleanup(targets,lambda _:False),'')
        game.terminate.assert_called_once()
        launcher.terminate.assert_called_once()

    def test_game_still_running_after_terminate_wait_reports_error_and_keeps_launcher(self):
        game,launcher,_=self._tree()
        targets=ge.snapshot(game.pid,None)
        game.terminate.side_effect=lambda:None
        self.assertIn('游戏仍在退出',ge.cleanup(targets,lambda _:False))
        game.terminate.assert_called_once()
        launcher.terminate.assert_not_called()

    def test_game_terminate_access_denied_reports_permission_error_and_keeps_launcher(self):
        game,launcher,_=self._tree()
        targets=ge.snapshot(game.pid,None)
        del game.info
        game.name.return_value=ge.GAME
        game.terminate.side_effect=psutil.AccessDenied()
        note=ge.cleanup(targets,lambda _:False)
        self.assertIn('权限不足',note)
        self.assertIn(ge.GAME,note)
        launcher.terminate.assert_not_called()

    def test_cancel_during_extended_game_wait_stops_immediately(self):
        game,launcher,_=self._tree()
        targets=ge.snapshot(game.pid,None)
        calls=0
        def cancel(_):
            nonlocal calls
            calls+=1
            return calls>=5
        self.assertEqual(ge.cleanup(targets,cancel),ge.CANCELLED)
        self.assertEqual(calls,5)
        game.terminate.assert_not_called()
        launcher.terminate.assert_not_called()

    def test_real_orphan_is_closed_but_same_binary_from_other_parent_survives(self):
        # Both web processes wait on stdin in the same binary. Only one is ours.
        game,web=self.paths[0],self.client_web
        for dest in (game,web):
            dest.parent.mkdir(parents=True)
            shutil.copyfile(Path(os.environ['SystemRoot'])/'System32/cmd.exe',dest)
        def run(*command):
            p=subprocess.Popen(command,cwd=web.parent,creationflags=subprocess.CREATE_NO_WINDOW,
                               stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.addCleanup(p.stdin.close)
            def stop():
                if p.poll() is None:p.terminate()
                p.wait(timeout=5)
            self.addCleanup(stop)
            return p
        other=run(str(web),'/d','/q')
        parent=run(str(game),'/d','/c','.\\'+web.name,'/d','/q')
        parent.stdin.write(b'echo ready>ready.txt\r\n')
        parent.stdin.flush()
        main=psutil.Process(parent.pid)
        for _ in range(100):
            if (web.parent/'ready.txt').is_file():break
            time.sleep(.05)
        else:self.fail('web child did not start')
        owned=[p for p in main.children() if Path(p.exe())==web]
        self.assertEqual(len(owned),1)
        child=owned[0]
        def stop_child():
            if child.is_running():
                child.terminate()
                child.wait(timeout=5)
        self.addCleanup(stop_child)
        pids={parent.pid,child.pid,other.pid}
        process_iter=psutil.process_iter
        with patch.object(psutil,'process_iter',lambda attrs:
                          (p for p in process_iter(attrs) if p.pid in pids)):
            targets=ge.snapshot(parent.pid,None)
            self.assertEqual([p.pid for p in targets.web.client],[child.pid])
            parent.terminate()
            parent.wait(timeout=5)
            self.assertTrue(child.is_running())
            self.assertEqual(ge.cleanup(targets,threading.Event().wait),'')
            self.assertFalse(child.is_running())
            self.assertIsNone(other.poll())

    def test_real_processes_in_temporary_installation(self):
        # Only the child PIDs created here are exposed to the cleanup routine.
        children=[]
        def stop_children():
            for child in children:
                if child.poll() is None:child.terminate()
                child.wait(timeout=5)
        self.addCleanup(stop_children)
        for path in self.paths:
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(Path(os.environ['SystemRoot'])/'System32/ping.exe',path)
            children.append(subprocess.Popen([str(path),'-n','45','127.0.0.1'],
                            creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL))
        pids={child.pid for child in children}
        process_iter=psutil.process_iter
        with patch.object(psutil,'process_iter',lambda attrs:
                          (p for p in process_iter(attrs) if p.pid in pids)):
            targets=ge.snapshot(children[0].pid,None)
            self.assertEqual({p.pid for p in targets[2]},{c.pid for c in children[1:5]})
            self.assertEqual(ge.cleanup(targets,threading.Event().wait),'')
            self.assertTrue(all(c.poll() is not None for c in children[:5]))
            self.assertTrue(all(c.poll() is None for c in children[5:]))
