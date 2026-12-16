"""Offline startup routes. No desktop interaction, subprocesses or real mouse events."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock

import numpy as np
import entry
from entry import Cue,Entry,Flow,classify,cv2

UPDATE=[('提示',641,263),('更新已完成，请重新启动游戏',639,357),('确认',642,474)]
TITLE=[('服务器',640,500),('点击进入游戏',642,575)]
LAUNCH=[('开始游戏',1100,575)]
ROOT=Path(__file__).resolve().parent


class TestEntry(unittest.TestCase):
    def test_launcher_information_dialog(self):
        data=[('获取配置异常',104,39),('请稍后重试或联系客服。(-25)',277,176),('好的',277,301)]
        self.assertEqual(entry.config_error(data,555,363),(639,597))
        for altered in (data[:-1],data+[('登录',200,260)],data[:1]+[('其他提示',277,176)]+data[-1:],
                        data[:2]+[('好的',12,50)],data[:2]+[('购买',277,301)]):
            self.assertIsNone(entry.config_error(altered,555,363))

    def test_confirm_requires_three_anchors(self):
        self.assertEqual(classify(UPDATE),Cue('confirm',(642,474)))
        for i in range(3):
            self.assertFalse(classify(UPDATE[:i]+UPDATE[i+1:]).point)
        for more in ([('确认',647,474)],[('请输入密码',360,225)],[('隐私政策',335,550)]):
            self.assertFalse(classify(UPDATE+more).point)
        self.assertFalse(classify([('确认',640,474),('是否花费体力',630,350)]).point)
        self.assertFalse(classify(UPDATE[:-1]+[('确认',340,215)]).point)
        self.assertFalse(classify(UPDATE,True).point)

    def test_context(self):
        self.assertEqual(classify(TITLE),Cue('enter',(642,575)))
        self.assertEqual(classify(LAUNCH,True),Cue('start',(1100,575)))
        self.assertFalse(classify(LAUNCH).point)
        self.assertEqual(classify([('点击任意处进入游戏',643,570)]).kind,'enter')
        self.assertFalse(classify([('白银之城',646,130),('继续',641,573)]).point)
        self.assertFalse(classify([('游戏运行中',1100,577)],True).point)
        for s in ('短信验证码','+86','登录','账号密码','二维码','手机登录'):
            self.assertEqual(classify(TITLE+[(s,640,300)]).kind,'auth')
        self.assertFalse(classify([('确认',600,500),*TITLE]).point)
        self.assertEqual(classify([('正在加载',640,500)]).kind,'loading')

    def test_english_title(self):
        menu=[('适龄提示',1230,78),('公告',1238,180),('设置',1238,247),('登出',1238,314)]
        parts=[('CLICK',554,508),('TO',634,508),('START',724,508)]
        for tokens in (parts,[('CLICK TO START',640,509)],[('CLICKTO',578,508),parts[2]]):
            self.assertEqual(classify(menu+tokens),Cue('enter',(640,509)))
            self.assertFalse(classify(menu+tokens+[('提示',640,280)]).point)
            self.assertFalse(classify(menu+tokens+[('验证码',640,387)]).point)
        for rows in (parts,menu,menu+parts[1:],menu[:-1]+parts):self.assertFalse(classify(rows).point)

    def test_collapsed_world_controls(self):
        from daily_vision import T
        reader=Mock()
        reader.words.return_value=[('Alt',1225,69)]
        img=np.zeros((720,1280,3),np.uint8)
        for key in ('mini_h','mini_tab','mini_alt'):
            x,y=T['xy_'+key]
            h,w=T[key].shape
            img[y:y+h,x:x+w]=T[key][:,:,None]
            cue=entry.recognize(img,False,reader)
            self.assertEqual(cue.kind,'idle' if key=='mini_h' else 'world')
            self.assertFalse(cue.point)
            from simple_combat import Setup
            step=Setup().propose(img)
            if key=='mini_alt':self.assertEqual(step.action,'menu')
            else:self.assertIsNone(step)

    def test_monthly_overlay(self):
        hint=[('点击空白处继续',640,632)]
        cue=Cue('reward',(640,632))
        self.assertEqual(classify(hint),cue)
        self.assertFalse(classify(hint,True).point)
        for other in ('账号登录','验证码','用户协议','支付','购买','确认','充值','选择奖励'):
            self.assertFalse(classify(hint+[(other,640,357)],reward=cue.point).point)
        self.assertFalse(classify([('点击空白处关闭',640,632)]).point)
        self.assertFalse(classify(hint,reward=(640,514)).point)
        rows=[(10,classify(TITLE))]*3+[(10,Cue('world'))]+[(10,cue)]*2+[(10,Cue('world'))]*2
        self.assertEqual(self.replay(rows),(entry.READY,[(10,(642,575)),(10,(640,632))],0))
        result,events,_=self.replay([(10,cue)]*12)
        self.assertIn('需要手动',result)
        self.assertEqual(events,[(10,(640,632))]*2)

    def test_monthly_font(self):
        img=np.full((720,1280,3),34,np.uint8)
        label=entry.REWARD_LABELS[0]
        h,w=label.shape
        img[600:600+h,580:580+w]=label[:,:,None]
        reader=Mock()
        reader.words.return_value=[]
        self.assertEqual(entry.recognize(img,False,reader),Cue('reward',(580+w//2,600+h//2)))
        reader.words.return_value=[('密码',640,260)]
        self.assertEqual(entry.recognize(img,False,reader).kind,'auth')

    def test_repeat_and_freshness(self):
        f=Flow()
        s=classify(UPDATE)
        self.assertFalse(f.stable((1,2),s))
        self.assertFalse(f.stable((1,3),s))
        self.assertTrue(f.stable((1,3),s))
        self.assertFalse(f.stable((1,3),Cue('confirm',(600,475))))
        f.mark((1,3),'confirm',6)
        self.assertFalse(f.can_send((1,3),s))
        self.assertFalse(f.can_send((6,4),s))

    def replay(self,sequence,folder=None,denied=False):
        # One entry per iteration. The first frame of a new window is used to focus it.
        task=Entry()
        tick=[-1]
        launches=[]
        events=[]
        def advance(_):
            tick[0]+=1
            return tick[0]>=len(sequence)
        def state():return sequence[tick[0]]
        def clock():return tick[0]*1.3+100
        def game():return state()[0] if state()[0]>=10 else 0
        def detect(*args):return state()[1]
        def dispatch(who,p,*args):
            events.append((who[0],p))
            return True
        with ExitStack() as stack:
            def stub(name,**kwargs):
                return stack.enter_context(patch('entry.'+name,**kwargs))
            stub('time',monotonic=clock)
            stub('down',return_value=False)
            stub('game_pids',side_effect=lambda:{game()} if game() else set())
            stub('locate',side_effect=game)
            stub('launcher_window',side_effect=lambda _:state()[0])
            stub('is_launcher',return_value=True)
            stub('is_game',return_value=True)
            stub('official',return_value=True)
            stub('subprocess.Popen',side_effect=lambda *a,**k:launches.append(a))
            stub('owner',side_effect=lambda h:(h,h))
            stub('read_only',return_value=denied)
            stub('focus')
            stub('w',GetForegroundWindow=lambda:state()[0],IsIconic=lambda h:False)
            stub('Capture').return_value.grab.return_value=np.full((720,1280,3),56,np.uint8)
            stub('Vision')
            stub('recognize',side_effect=detect)
            stub('click',side_effect=dispatch)
            stack.enter_context(patch.object(task.stop,'wait',side_effect=advance))
            result=task.loop('Launcher.exe',folder)
        return result,events,len(launches)

    def test_cold_start_update_to_world(self):
        trace=[(0,None)]+[(1,classify(LAUNCH,True))]*4+[(10,classify(UPDATE))]*4+[(0,None)]*9
        trace+=[(1,classify(LAUNCH,True))]*3+[(12,classify(TITLE))]*5+[(12,Cue('loading'))]*2+[(12,Cue('world'))]*2
        with tempfile.TemporaryDirectory() as d:
            result,events,count=self.replay(trace,Path(d))
            self.assertIn('已进入大世界',result)
            # The launcher is absent for over 10 seconds after the old game exits.
            self.assertEqual(count,2)
            self.assertEqual(events,[(1,(1100,575)),(10,(642,474)),(1,(1100,575)),(12,(642,575))])
            self.assertEqual({p.name for p in Path(d).iterdir()},{'confirm.jpg','loading.jpg'})

    def test_visible_launcher_is_reused(self):
        trace=[(10,classify(UPDATE))]*4+[(1,classify(LAUNCH,True))]*14+[(12,Cue('world'))]*3
        result,events,count=self.replay(trace)
        self.assertIn('已进入大世界',result)
        self.assertEqual(events,[(10,(642,474)),(1,(1100,575))])
        self.assertEqual(count,0)

    def test_auto_restart_and_auth(self):
        trace=[(10,classify(UPDATE))]*4+[(0,None)]*2+[(11,Cue('auth'))]*2
        result,events,count=self.replay(trace)
        self.assertEqual(result,entry.AUTH)
        self.assertEqual(events,[(10,(642,474))])
        self.assertEqual(count,0)
        self.assertEqual(self.replay(trace,denied=True),(entry.PERMISSION,[],0))
        result,events,count=self.replay(trace[:6]+[(11,classify(UPDATE))]*4)
        self.assertIn('重复重启',result)
        self.assertEqual(len(events),1)
        self.assertEqual(count,0)

    def test_no_click_on_lost_focus(self):
        with patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),patch('entry.read_only',return_value=False), \
             patch('entry.send') as send,patch('entry.win32api.SetCursorPos') as move:
            win.GetForegroundWindow.return_value=9
            self.assertFalse(entry.click((1,11),(1100,580),(720,1280),Mock(is_set=lambda:False),lambda h:True))
            move.assert_not_called()
            send.assert_not_called()
