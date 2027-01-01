"""Recovery regressions beyond the old five-frame retry budget."""
import unittest
from unittest.mock import patch

import game_mute
from tests.test_game_mute import FakeBackend as BaseBackend, FakeSession


class FakeBackend(BaseBackend):
    def __init__(self):
        super().__init__()
        self.enumerations=[]
        self.devices=set()

    def add(self,pid,key,muted=False,device="speaker"):
        self.devices.add(device)
        state=super().add(pid,key,muted)
        state.device=device
        return state

    def sessions(self,pid):
        self.enumerations.append(pid)
        result=[]
        for state in self.states:
            if state.pid==pid and state.device in self.devices:
                proxy=FakeSession(self,state)
                result.append(proxy)
                self.created.append(proxy)
        return result


class AudioRecovery82(unittest.TestCase):
    def assert_released(self,backend):
        self.assertTrue(all(proxy.released for proxy in backend.created))

    def test_restore_retry_survives_over_five_updates_and_is_throttled(self):
        backend=FakeBackend()
        game=backend.add(100,'game')
        gm=game_mute.GameMute(backend)
        with patch('game_mute.time.monotonic') as clock:
            clock.return_value=10.
            gm.update(100,True)
            self.assertTrue(game.muted)
            game.fail_next_get=True
            clock.return_value=12.
            gm.update(100,False)
            backend.devices.discard('speaker')
            backend.enumerations.clear()
            for step in range(10):
                clock.return_value=12.2+step*0.2
                gm.update(100,False)
            self.assertLessEqual(len(backend.enumerations),1)
            backend.devices.add('speaker')
            clock.return_value=14.2
            gm.update(100,False)
            self.assertFalse(game.muted)
        gm.close()
        self.assertEqual(backend.closed,1)
        self.assert_released(backend)

    def test_restore_retry_survives_over_five_direct_ticks(self):
        backend=FakeBackend()
        game=backend.add(100,'game')
        gm=game_mute.GameMute(backend)
        with patch('game_mute.time.monotonic',return_value=1.):
            gm.tick(100,True)
            game.fail_next_get=True
            gm.tick(100,False)
            backend.devices.discard('speaker')
            for _ in range(8):gm.tick(100,False)
            backend.devices.add('speaker')
            gm.tick(100,False)
            self.assertFalse(game.muted)
        gm.close()
        self.assert_released(backend)

    def test_retry_matches_exact_pid_and_key_across_devices(self):
        backend=FakeBackend()
        game=backend.add(100,'game',device='speaker')
        other_pid=backend.add(200,'game',muted=True,device='headset')
        other_key=backend.add(100,'other',muted=True,device='headset')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        self.assertTrue(game.muted)
        game.fail_next_get=True
        gm.tick(100,False)
        backend.states.remove(game)
        backend.devices.discard('speaker')
        gm.tick(100,False)
        gm.tick(100,False)
        self.assertTrue(other_pid.muted and other_key.muted)
        recovered=backend.add(100,'game',muted=True,device='headset')
        gm.tick(100,False)
        self.assertFalse(recovered.muted)
        self.assertTrue(other_pid.muted and other_key.muted)
        self.assertEqual(backend.set_calls,[('game',True),('game',False)])
        gm.close()
        self.assert_released(backend)

    def test_device_change_rearms_expired_restore_for_matching_session_only(self):
        backend=FakeBackend()
        game=backend.add(100,'game')
        gm=game_mute.GameMute(backend)
        with patch('game_mute.time.monotonic',return_value=1.) as clock:
            gm.update(100,True)
            game.fail_next_set=True
            gm.update(100,False)
            backend.devices.clear()
            clock.return_value=124.
            gm.update(100,False)
            other=backend.add(100,'other',muted=True)
            backend.enumerations.clear()
            gm.devices_changed()
            self.assertEqual(backend.enumerations,[])
            gm.update(100,False)
            self.assertFalse(game.muted)
            self.assertTrue(other.muted)
            gm.close()
            self.assert_released(backend)

    def test_close_makes_final_restore_attempt_when_throttled_or_expired(self):
        backend=FakeBackend()
        game=backend.add(100,'game')
        gm=game_mute.GameMute(backend)
        with patch('game_mute.time.monotonic') as clock:
            clock.return_value=1.
            gm.update(100,True)
            game.fail_next_get=True
            gm.update(100,False)
            backend.devices.discard('speaker')
            clock.return_value=1.2
            gm.update(100,False)
            backend.devices.add('speaker')
            clock.return_value=2.0
            gm.update(100,False)
            self.assertTrue(game.muted)
            clock.return_value=100.
            gm.update(100,False)
            self.assertTrue(game.muted)
            gm.close()
            self.assertFalse(game.muted)
        self.assertEqual(backend.closed,1)
        self.assert_released(backend)


if __name__=='__main__':unittest.main()