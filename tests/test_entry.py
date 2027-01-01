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
SAVED=[('138****0000',530,325),('一键登录',640,454),('登录其他账号',640,494)]
CN_MENU=[('公告',1238,182),('设置',1237,250),('登出',1238,316),('修复',1236,382),
         ('退出',1238,664),('版本号：1.0.0.41',82,682)]
CN_LOGO=CN_MENU+[('白银之城',631,328)]


class TestEntry(unittest.TestCase):
    def test_start_caption_survives_clipped_logo_subtitle_in_centre_crop(self):
        full=CN_MENU+[('CLI',530,508),('CK',577,508),('START',724,508)]
        img=np.zeros((720,1280,3),np.uint8)
        def read(center):
            reader=Mock()
            reader.words.side_effect=[center,full,[('CLICKTOSTART',641,508)]]
            return entry.recognize(img,False,reader)
        first=read([('ACE',677,372)])
        self.assertEqual(first,Cue('enter',entry.TITLE_POINT))
        self.assertEqual(read([('LACE',672,374)]),first)
        self.assertEqual(self.replay([(10,first)]*2,background=True)[1],[(10,entry.TITLE_POINT)])
        for extra in [('ACE',640,372),('ACE',677,342),('PLACE',677,372),
                      ('确认',677,372),('其他弹窗',636,342),('登录验证',680,350)]:
            with self.subTest(extra=extra):
                self.assertFalse(entry.title_obstructed([('ACE',677,372)]))
                self.assertTrue(entry.title_obstructed([('ACE',677,372),extra]))
                self.assertFalse(read([('ACE',677,372),extra]).point)
        for caption in ([],[('CLICK',640,508)]):
            self.assertFalse(classify(CN_MENU+[('ACE',677,372)]+caption).point)

    def test_partial_caption_in_center_crop_never_counts_as_blank(self):
        img=np.zeros((720,1280,3),np.uint8)
        for partial in ('START','CLICK','重新登录','其他按钮'):
            reader=Mock()
            reader.words.side_effect=[[(partial,618,506)],CN_LOGO,[],[]]
            result=entry.recognize(img,False,reader)
            self.assertFalse(result.missing_caption or result.point)

    def test_launcher_and_login_receipts_veto_sensitive_actions_outside_the_button(self):
        reader=Mock()
        img=np.zeros((720,1280,3),np.uint8)
        monthly=[('剩余天数：20天',630,190),('点击领取',640,560)]
        after=[monthly[0],('点击空白区域关闭',640,560)]
        reward=[(entry.CONTINUE,640,575)]
        news=[('版本更新公告',120,110),('签到活动',173,295),('领取奖励',220,364),('官方社区',90,670)]
        for button in (LAUNCH,[('Start Game',1100,575)]):
            self.assertEqual(classify(button+news,True),Cue('start',(1100,575)))
            reader.words.side_effect=[news,button]
            self.assertEqual(entry.recognize(img,True,reader),Cue('start',(1100,575)))
        for label,kind in ((monthly,'monthly'),(after,'monthly_close'),(reward,'reward')):
            prizes=[('月卡奖励',613,250),('获得道具',670,275),('体力',722,315),('精力',755,366)]
            self.assertEqual(classify(label+prizes).kind,kind)
        for warning in ('购买','付款10','扣款','消费30','支付','使用精力30','订购','是否确认',
                        '切换大区','切换角色','選擇地區','更换服务器','验证码','Top-up',
                        'Charge','Use Stamina','Confirm','Change Character','Switch Region'):
            edge=[(warning,220,540)]
            with self.subTest(warning=warning):
                for button in (LAUNCH,[('Start Game',1100,575)]):
                    self.assertFalse(classify(button+edge,True).point)
                    reader.words.side_effect=[edge,button]
                    self.assertFalse(entry.recognize(img,True,reader).point)
                    reader.words.side_effect=[news,button+edge]
                    self.assertFalse(entry.recognize(img,True,reader).point)
                for label in (monthly,after,reward):
                    self.assertFalse(classify(label+edge).point)
        for left,right in (('付','款'),('切換','大區'),('Use','Energy'),('Top','-up'),('确','认')):
            split=[(right,230,545),('其他',115,305),(left,180,540)]
            self.assertFalse(classify(LAUNCH+split,True).point)
            self.assertFalse(classify(monthly+split).point)
            self.assertFalse(classify(reward+split).point)

    def test_receipt_template_cannot_overrule_local_warning(self):
        reader=Mock()
        img=np.zeros((720,1280,3),np.uint8)
        with patch('entry.reward_label',return_value=((640,600),.92)):
            for label in ('扣款','付款','切换角色','Verify now','Top-up','Use Energy','Confirm'):
                reader.words.side_effect=[[],[(label,640,602)],[]]
                self.assertFalse(entry.recognize(img,False,reader).point,label)
            reader.words.side_effect=[[],[(entry.CONTINUE,640,602)],[]]
            self.assertEqual(entry.recognize(img,False,reader),Cue('reward',(640,600)))

    def test_receipt_heading_in_center_requires_an_independent_receipt_footer(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        days=('剩余天数：20天',630,190)
        with patch('entry.reward_label',return_value=((),0)):
            for heading,full,kind in (
                    ('月卡奖励',[days,('点击领取',640,560)],'monthly'),
                    ('小月卡奖励',[days,('点击空白区域关闭',640,560)],'monthly_close'),
                    ('获得道具',[(entry.CONTINUE,640,562)],'reward')):
                center=[(heading,635,250),('体力',672,296),('精力',682,330)]
                reader.words.side_effect=[center,full+center]
                self.assertEqual(entry.recognize(img,False,reader).kind,kind)
                for alternate in (TITLE,UPDATE,[],[('领取',640,566)]):
                    reader.words.side_effect=[center,alternate]
                    self.assertFalse(entry.recognize(img,False,reader).point)
                for warning in ('确认','Confirm','购买','切换角色','领取奖励','Top-up','Claim'):
                    reader.words.side_effect=[center+[(warning,640,475)],full]
                    self.assertFalse(entry.recognize(img,False,reader).point)

    def test_chinese_title_requires_unobstructed_menu_center_and_logo_retry(self):
        reader=Mock()
        img=np.zeros((720,1280,3),np.uint8)
        menu=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
              ('退出',1238,664),('版本号:1.0.0.36',84,682)]
        caption=[('CLICK TO START',640,509)]
        logo=[('白银之城',635,335)]
        for warning in ('选择大区','切换大区','更换服务器','更換伺服器','切换角色','连接失败','操作失败',
                        '验证码','付款10','Please log in','Change Server','Switch Character','其他弹窗'):
            with self.subTest(warning=warning):
                extra=[(warning,640,308)]
                self.assertFalse(classify(menu+caption+extra).point)
                for frames in ([extra,menu+caption],[[],menu,[],[],logo+extra]):
                    reader.words.side_effect=frames
                    cue=entry.recognize(img,False,reader)
                    self.assertFalse(cue.point or cue.stage=='title_hint')
                if warning!='其他弹窗':
                    self.assertFalse(classify(TITLE+extra).point)
        for warning in ('选择大区','切换大区','更换服务器','更換伺服器','選擇地區'):
            self.assertEqual(classify(TITLE+[(warning,640,330)]).kind,'server')
        reader.words.side_effect=[logo,menu+caption]
        self.assertEqual(entry.recognize(img,False,reader),Cue('enter',(640,509)))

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

    def test_title_without_caption_requires_unobstructed_full_layout(self):
        rows=[('适龄提示',1232,76),('公告',1237,181),('设置',1238,248),('白银之城',632,330),
              ('登出',1238,314),('修复',1238,380),('退出',1238,664),('版本号：1.0.0.36',84,682)]
        self.assertEqual(classify(rows),Cue('enter',(640,509)))
        for i in range(1,len(rows)):
            self.assertFalse(classify(rows[:i]+rows[i+1:]).point)
            self.assertFalse(classify(rows[:i]+[(rows[i][0],1,1)]+rows[i+1:]).point)
        for label in ('退出登录','保留登录记录','网络连接失败','一键登录','请选择','点击重试','正在加载','CLICK START'):
            self.assertFalse(classify(rows+[(label,640,509)]).point,label)
        self.assertFalse(classify(rows,launcher=True).point)

    def test_title_rechecks_logo_after_full_frame_miss(self):
        menu=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
              ('退出',1238,664),('版本号:1.0.0.36',84,682)]
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        for logo,kind in [([], 'idle'),([('白银之城',630,330)],'enter'),([('白银城',630,330)],'idle')]:
            reader.words.side_effect=[[],menu,[],[],logo]
            self.assertEqual(entry.recognize(img,False,reader).kind,kind)
        local=Mock(return_value=True)
        self.assertFalse(classify(menu,read_title=lambda:[('START',728,508)],read_logo=local).point)
        local.assert_not_called()
        misread=menu+[('门银之城',631,332)]
        self.assertFalse(classify(misread).point)
        self.assertEqual(classify(misread,read_logo=local),Cue('enter',(640,509)))
        local.assert_called_once_with()

    def test_local_caption_retry_requires_menu_and_complete_text(self):
        rows=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('CLICK',554,508),('START',728,508)]
        local=Mock(return_value=[('CLICKTOSTART',640,509)])
        for extra in ('确认','登录','用户协议','正在检查资源完整性'):
            self.assertFalse(classify(rows+[(extra,640,310)],read_title=local).point)
        self.assertFalse(classify(rows[1:],read_title=local).point)
        local.assert_not_called()
        self.assertEqual(classify(rows,read_title=local),Cue('enter',(640,509)))
        local.return_value=[('CLICK',554,508),('START',728,508)]
        self.assertFalse(classify(rows,read_title=local).point)

    def test_cn_logo_fragments_only_allow_a_new_exact_read_in_the_logo_box(self):
        for text in ('银之城','门银城','白银城','门银之城','日银之城'):
            with self.subTest(text=text):
                rows=CN_MENU+[(text,631,332)]
                weak=classify(rows)
                self.assertEqual((weak.kind,weak.stage,weak.point),('idle','title_hint',()))
                self.assertFalse(weak.missing_caption)
                self.assertTrue(classify(rows,read_logo=lambda:True).missing_caption)
                for bad in (CN_MENU+[(text,631,450)],rows+[('验证码',630,423)],
                            rows+[('START',640,509)],rows+[('取消',700,477)]):
                    self.assertFalse(classify(bad,read_logo=lambda:True).missing_caption)

    def test_dim_title_is_reread_without_accepting_partial_caption(self):
        img=np.zeros((720,1280,3),np.uint8)
        menu=[('公告',1237,181),('设置',1238,248),('登出',1238,314)]
        reader=Mock()
        for caption,kind in [('CLICK TO START','enter'),('CLICK START','idle')]:
            reader.words.side_effect=[[],menu,[('CLL',533,508),('TOSTART',686,508)],[(caption,640,509)]]
            self.assertEqual(entry.recognize(img,False,reader).kind,kind)

    def test_new_loading_labels(self):
        for text in ('资源下载并解压中.', '校验资源完整性','正在检查资源完整性·'):
            self.assertEqual(classify([('适龄提示',1232,76),(text,634,612)]),Cue('resources'))
        self.assertEqual(classify([('重归白银城',80,630)]),Cue('loading'))
        self.assertFalse(classify([('剩余时间：61天23小时',94,658)]).point)

    def test_global_integrity_progress_is_not_account_verification(self):
        for label,kind in [('Verifying resource integrity...', 'resources'),
                           ('Checking game resources 35%', 'resources'),
                           ('Resource Verification', 'resources'),
                           ('Downloading resources', 'resources'),
                           ('Compiling shaders...', 'loading'), ('Loading...', 'loading'),
                           ('Connecting to server...', 'connecting')]:
            rows=[(label,640,615)]
            with self.subTest(label=label):
                self.assertEqual(classify(rows),Cue(kind))
                for t,expected in [('登录','auth'),('一键登录','auth'),('Verification code','auth'),('Select a server','server'),
                                   ('User agreement','review'),('Choose a character','auth')]:
                    self.assertEqual(classify(rows+[(t,640,350)]).kind,expected)
                self.assertEqual(classify(rows+SAVED),Cue('saved_login'))
                self.assertFalse(classify(rows+TITLE+[('Pay $10',640,350)]).point)
        for label in ('Account verification','Verify your email','Verification code',
                      'Resource verification code','User verification'):
            self.assertEqual(classify([(label,640,615)]).kind,'auth')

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

    def test_folded_world_on_bright_paving(self):
        import daily_vision as dv
        from simple_combat import Setup
        img=np.full((720,1280,3),233,np.uint8)
        reader=Mock()
        reader.words.return_value=[]
        for k,(l,t,r,b) in [('mini_h',(40,5,53,19)),('mini_alt',(5,4,37,15)),('mini_tab',(58,4,84,16))]:
            x,y=dv.T['xy_'+k]
            img[y+t:y+b,x+l:x+r]=dv.T[k][t:b,l:r,None]
            expected=k=='mini_tab'
            self.assertEqual(entry.recognize(img,False,reader).kind=='world',expected)
            self.assertEqual(dv.navigation(img)=='world',expected)
        self.assertFalse(dv.has(dv.gray(img),'mini_tab',.70))
        self.assertEqual(Setup().propose(img).action,'menu')
        self.assertFalse(dv.compact(img//3))
        with patch('entry.reward_label',return_value=((650,600),.92)):
            self.assertEqual(entry.recognize(img,False,reader).kind,'reward')

    def test_folded_world_tab_keycap_around_080_is_still_world(self):
        import daily_vision as dv
        from simple_combat import Setup
        img=np.full((720,1280,3),233,np.uint8)
        for k in ('mini_h','mini_alt'):
            x,y=dv.T['xy_'+k]
            t=dv.T[k]
            img[y:y+t.shape[0],x:x+t.shape[1]]=t[:,:,None]
        kt=dv._KEYCAPS['mini_tab']
        kx,ky=map(int,dv._KEYCAPS['xy_mini_tab'])
        h,w=kt.shape
        # The real folded-HUD screenshot measured about 0.81 for Tab. Reproduce
        # that score: it must fail the old 0.87 cut yet still be recognized.
        rng=np.random.default_rng(1)
        noisy=np.clip(kt.astype(np.float32)+rng.normal(0,40,(h,w)),0,255).astype(np.uint8)
        img[ky:ky+h,kx:kx+w]=noisy[:,:,None]
        g=dv.gray(img)
        self.assertFalse(dv.page(g))
        self.assertFalse(dv.visible(g,'mini_tab',.87,bank=dv._KEYCAPS))
        self.assertTrue(dv.visible(g,'mini_tab',.78,bank=dv._KEYCAPS))
        self.assertTrue(dv.compact(img))
        self.assertEqual(dv.navigation(img),'world')
        reader=Mock()
        reader.words.return_value=[]
        self.assertEqual(entry.recognize(img,False,reader).kind,'world')
        self.assertEqual(Setup().propose(img).action,'menu')

    def test_folded_world_accepts_noisier_tab_keycap_with_alt_and_h(self):
        import daily_vision as dv
        img=np.full((720,1280,3),233,np.uint8)
        for k in ('mini_h','mini_alt'):
            x,y=dv.T['xy_'+k]
            t=dv.T[k]
            img[y:y+t.shape[0],x:x+t.shape[1]]=t[:,:,None]
        kt=dv._KEYCAPS['mini_tab']; kx,ky=map(int,dv._KEYCAPS['xy_mini_tab']); h,w=kt.shape
        rng=np.random.default_rng(1)
        noisy=np.clip(kt.astype(np.float32)+rng.normal(0,50,(h,w)),0,255).astype(np.uint8)
        img[ky:ky+h,kx:kx+w]=noisy[:,:,None]
        g=dv.gray(img)
        # Score is below the old .78 cut, but Alt+H are intact and the new
        # .68 Tab threshold still recognizes the folded world.
        self.assertFalse(dv.visible(g,'mini_tab',.78,bank=dv._KEYCAPS))
        self.assertTrue(dv.visible(g,'mini_tab',.68,bank=dv._KEYCAPS))
        self.assertTrue(dv.compact(img))
        self.assertEqual(entry.recognize(img,False,Mock()).kind,'world')

    def test_monthly_overlay(self):
        hint=[('点击空白处继续',640,632)]
        cue=Cue('reward',(640,632))
        self.assertEqual(classify(hint),cue)
        self.assertFalse(classify(hint,True).point)
        for other in ('账号登录','验证码','用户协议','支付','购买','确认','充值','选择奖励','营业完成','经营评分','营业失败'):
            self.assertFalse(classify(hint+[(other,640,357)],reward=cue.point).point)
        self.assertFalse(classify([('点击空白处关闭',640,632)]).point)
        self.assertFalse(classify(hint,reward=(640,514)).point)
        rows=[(10,classify(TITLE))]*3+[(10,Cue('world'))]+[(10,cue)]*2+[(10,Cue('world'))]*2
        self.assertEqual(self.replay(rows),(entry.READY,[(10,(642,575)),(10,(640,632))],0))
        result,events,_=self.replay([(10,cue)]*12)
        self.assertEqual(result,entry.STOP)  # The replay ended during a read-only pause.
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

    def test_wake_requires_hidden_cursor_and_idle_foreground(self):
        for case in ('ready','visible','switched','busy','held','stopped','changed'):
            with self.subTest(case=case), ExitStack() as stack:
                w=stack.enter_context(patch('entry.w'))
                api=stack.enter_context(patch('entry.win32api'))
                stack.enter_context(patch('entry.owner',return_value=(10,11 if case=='changed' else 10)))
                stack.enter_context(patch('entry.is_game',return_value=True))
                stack.enter_context(patch('entry.read_only',return_value=False))
                stack.enter_context(patch('entry.pressed',return_value=case=='held'))
                stop=Mock()
                stop.is_set.return_value=False
                stop.wait.return_value=case=='stopped'
                w.GetForegroundWindow.side_effect=[10,99 if case=='switched' else 10]
                w.IsIconic.return_value=False
                w.IsWindowEnabled.return_value=True
                w.GetCursorInfo.return_value=(int(case=='visible'),0,(1,1))
                api.GetLastInputInfo.side_effect=[1,2 if case=='busy' else 1]
                self.assertEqual(bool(entry.wake_login_cursor((10,10),stop)),case=='ready')
                if case=='ready':api.mouse_event.assert_called_once_with(entry.wc.MOUSEEVENTF_MOVE,3,0,0,0)
                else:api.mouse_event.assert_not_called()

    def test_visible_title_nudge_rechecks_location_status_and_deadline(self):
        for case in ('ready','ordinary','busy','late_input','changed','hidden','overlay',
                     'outside','suppressed','expired','switched','hotkey','read_only'):
            with self.subTest(case=case), ExitStack() as stack:
                w=stack.enter_context(patch('entry.w'))
                api=stack.enter_context(patch('entry.win32api'))
                stack.enter_context(patch('entry.owner',return_value=(10,10)))
                stack.enter_context(patch('entry.is_game',return_value=True))
                stack.enter_context(patch('entry.read_only',return_value=case=='read_only'))
                stack.enter_context(patch('entry.pressed',return_value=False))
                stack.enter_context(patch('entry.down',return_value=case=='hotkey'))
                stack.enter_context(patch('entry.hotkey_vk',return_value=119))
                stack.enter_context(patch('entry.time.monotonic',return_value=10.))
                stop=Mock()
                stop.is_set.return_value=stop.wait.return_value=False
                w.GetForegroundWindow.side_effect=[10,10,99 if case=='switched' else 10]
                w.IsIconic.return_value=False
                w.IsWindowEnabled.return_value=True
                w.WindowFromPoint.side_effect=[99 if case=='outside' else 10,10,99 if case=='overlay' else 10]
                w.GetCursorInfo.side_effect=[(2 if case=='suppressed' else 1,0,(60,60)),
                                             (0 if case=='hidden' else 1,0,(60,60)),
                                             (1,0,(61 if case=='changed' else 60,60))]
                api.GetLastInputInfo.side_effect=[1,2 if case=='busy' else 1,2 if case=='late_input' else 1]
                sent=entry.wake_login_cursor((10,10),stop,allow_visible=case!='ordinary',
                                             until=9.9 if case=='expired' else 11.)
                self.assertEqual(bool(sent),case=='ready')
                if sent:api.mouse_event.assert_called_once_with(entry.wc.MOUSEEVENTF_MOVE,3,0,0,0)
                else:api.mouse_event.assert_not_called()

    def test_title_wake_is_bounded_and_requires_fresh_authorization(self):
        hints=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
               ('退出',1238,664),('版本号:1.0.0.36',84,682)]
        with patch('entry.wake_login_cursor',return_value=True) as wake:
            events=[]
            self.assertEqual(self.replay([(10,classify(hints))]*8,progress=events)[1],[])
            wake.assert_called_once()
            self.assertTrue(wake.call_args.kwargs['allow_visible'])
            self.assertIsNotNone(wake.call_args.kwargs['until'])
            self.assertEqual(events.count(entry.TITLE_MOVE),1)
            wake.reset_mock()
            for rows in ([],hints+[('提示',640,258)],SAVED[1:]):
                self.assertEqual(self.replay([(10,classify(rows))]*6)[1],[])
            self.replay([(10,classify(TITLE))]*6,background=True)
            wake.assert_not_called()
            # Focus, two stable frames, wake, then only one new frame.
            self.assertEqual(self.replay([(10,classify(TITLE))]*4)[1],[])
            wake.assert_called_once()
            self.assertEqual(self.replay([(10,classify(TITLE))]*5)[1],[(10,(642,575))])
            other=classify([('139****0000',530,325)]+SAVED[1:])
            self.assertEqual(self.replay([(10,classify(SAVED))]*4+[(10,other)])[1],[])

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

    def replay(self,sequence,folder=None,denied=False,overlap=0,multiple=False,step=1.3,background=None,
               launch=True,starting=0,sole=None,monthly=True,uid='',valid_path=True,profile=entry.DEFAULT_SERVER,channel=None,
               f8_after=None,progress=None,retry_game=None,retry_uid='',retry_probe=None,missing_frames=0,
               running_game_only=False):
        # One entry per iteration. The first frame of a new window is used to focus it.
        task=Entry()
        task.run_identity=retry_game
        task.run_uid=retry_uid
        if progress is not None:task.progress.connect(progress.append)
        task.server_profile=profile
        task.plan=Mock(background=bool(background),launch=launch,monthly_prompt=monthly,
                       running_game_only=running_game_only)
        tick=[-1]
        launches=[]
        events=[]
        def advance(_):
            tick[0]+=1
            return tick[0]>=len(sequence)
        def state():return sequence[tick[0]]
        def clock():return tick[0]*step+100
        def game():return state()[0] if state()[0]>=10 else 0
        def detect(*args):return state()[1]
        def dispatch(who,p,*args,mouse_guard=False):
            events.append((who[0],p))
            return True
        def retry(who,cue,layout,stop,refresh,*,cursor_sync,mouse_guard=False,valid=None):
            if retry_probe:
                if not retry_probe(refresh):return 'changed'
            elif not refresh():return 'changed'
            if valid and not valid(who[0]):return 'changed'
            dispatch(who,cue.point)
            return 'sent'
        with ExitStack() as stack:
            def stub(name,**kwargs):
                return stack.enter_context(patch('entry.'+name,**kwargs))
            stub('time',monotonic=clock,time=entry.monthly_ledger.time.time)
            if isinstance(uid,list):stub('read_uid',side_effect=uid)
            else:stub('read_uid',return_value=uid)
            stub('down',side_effect=lambda key:key==0x77 and f8_after is not None and tick[0]>=f8_after)
            stub('game_channel',return_value=channel)
            stub('game_pids',side_effect=lambda:{21,22} if tick[0]<overlap else
                 ({10} if tick[0]<starting else ({game()} if game() else set())))
            stub('multiple_game_windows',return_value=multiple)
            stub('sole_current_game',return_value=sole)
            stub('locate',side_effect=game)
            stub('game_identity',side_effect=lambda h:(h,h,100.))
            stub('launcher_window',side_effect=lambda _:state()[0])
            stub('is_launcher',return_value=True)
            stub('is_game',return_value=True)
            stub('official',return_value=valid_path)
            stub('subprocess.Popen',side_effect=lambda *a,**k:launches.append(a))
            stub('owner',side_effect=lambda h:(h,h))
            stub('read_only',return_value=denied)
            focus=stub('focus')
            stub('w',GetForegroundWindow=lambda:state()[0] if background is None else 99,IsIconic=lambda h:False)
            grab=stub('Capture').return_value.grab
            grab.return_value=np.full((720,1280,3),56,np.uint8)
            if missing_frames:
                def delayed_frame(_):
                    if tick[0]<missing_frames:raise RuntimeError('窗口画面不可用，等待游戏恢复')
                    return grab.return_value
                grab.side_effect=delayed_frame
            stub('Vision')
            stub('recognize',side_effect=detect)
            stub('click',side_effect=dispatch)
            stub('retry_monthly',side_effect=retry)
            stub('retry_title',side_effect=retry)
            stub('retry_confirm',side_effect=retry)
            stack.enter_context(patch.object(task.stop,'wait',side_effect=advance))
            result=task.loop('Launcher.exe',folder)
            if background:focus.assert_not_called()
        return result,events,len(launches)

    def test_outer_retry_does_not_transfer_to_new_or_reused_window_or_start_game(self):
        for h,old in ((11,(10,10,100.)),(10,(10,10,99.)),(0,(10,10,100.))):
            with self.subTest(h=h):
                result,events,starts=self.replay([(h,Cue('world'))]*8,background=True,retry_game=old)
                self.assertIn('窗口已变化',result)
                self.assertEqual((events,starts),([],0))

    def test_outer_retry_rechecks_observed_uid_and_refuses_saved_login(self):
        before='1000000001'
        options=dict(background=True,retry_game=(10,10,100.),retry_uid=before,monthly=False)
        frames=[(10,Cue('resume',stage='menu'))]*12
        self.assertEqual(self.replay(frames,uid=before,**options),(entry.READY,[],0))
        self.assertEqual(self.replay(frames,uid='',**options),(entry.STOP,[],0))
        self.assertEqual(self.replay(frames,uid=before,f8_after=1,**options),(entry.STOP,[],0))
        result,events,starts=self.replay(frames,uid='1000000002',**options)
        self.assertIn('账号已变化',result)
        self.assertEqual((events,starts),([],0))
        result,events,starts=self.replay([(10,classify(SAVED))]*12,**options)
        self.assertIn('登录状态改变',result)
        self.assertEqual((events,starts),([],0))

    def test_outer_retry_stops_on_one_conflict_even_if_the_other_uid_is_missing(self):
        uid,other='1000000001','1000000002'
        for kind in ('world','resume'):
            frames=[(10,Cue(kind))]*12
            for samples in ([other,'',uid,uid],[uid,other,uid,uid],['',other,'',uid,uid]):
                result,events,starts=self.replay(frames,background=True,retry_game=(10,10,100.),
                                                 retry_uid=uid,uid=samples,monthly=False)
                self.assertIn('账号已变化',result)
                self.assertEqual((events,starts),([],0))

    def test_outer_retry_recovers_when_same_account_reappears(self):
        uid='1000000001'
        frames=[(10,Cue('resume',stage='menu'))]*12
        self.assertEqual(self.replay(frames,background=True,retry_game=(10,10,100.),retry_uid=uid,
                                     uid=['',uid,uid]),(entry.READY,[],0))

    def test_cold_start_update_to_world(self):
        trace=[(0,None)]+[(1,classify(LAUNCH,True))]*4+[(10,classify(UPDATE))]*4+[(0,None)]*9
        trace+=[(1,classify(LAUNCH,True))]*3+[(12,classify(TITLE))]*5+[(12,Cue('loading'))]*2+[(12,Cue('world'))]*9
        with tempfile.TemporaryDirectory() as d:
            result,events,count=self.replay(trace,Path(d))
            self.assertIn('已进入大世界',result)
            # The launcher is absent for over 10 seconds after the old game exits.
            self.assertEqual(count,2)
            self.assertEqual(events,[(1,(1100,575)),(10,(642,474)),(1,(1100,575)),(12,(642,575))])
            self.assertEqual({p.name for p in Path(d).iterdir()},{'confirm.jpg','loading.jpg'})

    def test_global_waits_for_manual_server_and_saved_login_then_resumes(self):
        from server_profile import ServerProfile
        profile=ServerProfile('global','EU')
        for text in ('选择服务器','切换区服','Select Server','Switch Server'):
            cue=classify([(text,600,300),('Start Game',1100,575)],True)
            self.assertEqual(cue,Cue('server'))
        self.assertEqual(classify([('Sign In',555,244)]),Cue('auth'))
        frames=[(10,classify(SAVED))]*5+[(10,cue)]*4+[(10,Cue('world'))]*12
        self.assertEqual(self.replay(frames,profile=profile),(entry.READY,[],0))

    def test_global_title_after_manual_login_needs_caption_after_one_wake(self):
        from server_profile import ServerProfile
        rows=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
              ('退出',1238,664),('版本号:1.0.0.36',84,682),('白银之城',630,330)]
        hint=classify(rows)
        self.assertTrue(hint.missing_caption)
        self.assertFalse(Flow().can_send((10,10),hint))
        with patch('entry._retry_background') as retry:
            self.assertEqual(entry.retry_title((10,10),hint,entry.Viewport(1080,1920),Mock(),Mock()),'changed')
            retry.assert_not_called()
        caption=classify(rows+[('CLICK TO START',635,512)])
        self.assertFalse(hint.matches(caption))
        profile=ServerProfile('global','EU')
        login=[(10,Cue('auth'))]*3
        title=[(10,hint)]*8
        for bg in (None,True):
            with self.subTest(background=bg),patch('entry.wake_login_cursor',return_value=True) as fg, \
                 patch('entry.wake_background_title',return_value=True) as post:
                result,clicks,_=self.replay(login+title+[(10,caption)]*2,profile=profile,background=bg)
                self.assertEqual(clicks,[(10,(640,509))])
                self.assertEqual((fg.call_count,post.call_count),(0,1) if bg else (1,0))
        with patch('entry.wake_background_title',return_value=True) as post:
            self.assertFalse(self.replay(login+title+[(10,caption)],profile=profile,background=True)[1])
            post.assert_called_once()
            post.reset_mock()
            for seq,options in [(login+title,dict(launch=False)),(login+title,dict(f8_after=4)),
                                 ([(10,Cue('server'))]*7,{}),([(10,Cue('idle'))]*9,{})]:
                self.assertFalse(self.replay(seq,profile=profile,background=True,**options)[1])
            post.assert_not_called()

    def test_visible_title_wakes_once_without_using_a_missing_caption_to_enter(self):
        from server_profile import ServerProfile
        cn=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
            ('退出',1238,664),('版本号:1.0.0.36',84,682)]
        en=[('Notices',1221,181),('Settings',1218,248),('Log Out',1228,314),
            ('Repair',1230,380),('Exit',1236,664),('Version 1.0.0.36',109,682)]
        login=[(10,Cue('resources'))]*2+[(10,Cue('auth'))]*2
        for menu,profile,bg in [(en,ServerProfile('global','EU'),None),
                                (cn,entry.DEFAULT_SERVER,True),(cn,entry.DEFAULT_SERVER,None),
                                (cn+[('白银之城',632,330)],entry.DEFAULT_SERVER,True)]:
            caption=classify(menu+[('CLICK TO START',640,509)])
            for count in (0,1,2):
                with (self.subTest(channel=profile.channel,bg=bg,caption_frames=count,logo=len(menu)>6),
                      patch('entry.wake_login_cursor',return_value=False) as physical,
                      patch('entry.wake_background_title',return_value=True) as local):
                    frames=login+[(10,classify(menu))]*8+[(10,caption)]*count
                    progress=[]
                    clicks=self.replay(frames,profile=profile,background=bg,progress=progress)[1]
                    self.assertEqual(clicks,[(10,entry.TITLE_POINT)] if count==2 else [])
                    local.assert_called_once()
                    self.assertEqual(bool(local.call_args.kwargs.get('foreground')),not bg)
                    if bg:physical.assert_not_called()
                    if not profile.international:self.assertFalse(any('国际服' in t for t in progress))

    def test_cn_background_blank_title_waits_then_rechecks_twice_and_sends_once(self):
        hint=classify(CN_LOGO)
        self.assertTrue(hint.missing_caption)
        options=dict(step=1,background=True,channel=entry.LAUNCHER)
        log=[]
        def probe(identity,cue,layout,stop,refresh,*,cursor_sync,mouse_guard,valid):
            self.assertEqual(identity,(10,10))
            self.assertTrue(cue.matches(hint))
            self.assertFalse(cursor_sync or mouse_guard)
            self.assertTrue(refresh())
            self.assertTrue(refresh())
            self.assertTrue(valid(identity[0]))
            with patch('entry.game_identity',return_value=(10,10,999.)):
                self.assertFalse(valid(identity[0]))
            return 'sent'
        with (patch('entry.wake_background_title',return_value=True) as wake,
              patch('entry.pressed',return_value=False),patch('entry._retry_background',side_effect=probe) as send):
            title=[(10,hint)]
            self.replay(title*11,**options)
            send.assert_not_called()
            wake.reset_mock()
            frames=[(10,Cue('auth'))]*2+[(10,Cue('resources'))]*3+[(10,Cue('loading'))]*2
            frames+=title*35+[(10,Cue('world'))]*13
            self.assertEqual(self.replay(frames,progress=log,**options),(entry.READY,[],0))
            wake.assert_called_once()
            send.assert_called_once()
            self.assertIn(entry.TITLE_CHECK,log)
            self.assertEqual(log.count(entry.TITLE_PROBE),1)
            self.assertIn(entry.TITLE_PENDING,log)

    def test_cn_probe_flickering_logo_rereads_without_repeating_activation(self):
        hint=classify(CN_LOGO)
        weak=classify(CN_MENU+[('门银之城',630,332)])
        def probe(identity,cue,layout,stop,refresh,**_):
            for _ in range(2):
                with patch('entry.recognize',side_effect=[weak,weak,hint]) as read:
                    self.assertTrue(refresh())
                    self.assertEqual(read.call_count,3)
            return 'sent'
        with (patch('entry.wake_background_title',return_value=True),
              patch('entry.pressed',return_value=False),patch('entry._retry_background',side_effect=probe) as send):
            log=[]
            self.replay([(10,hint)]*35,background=True,channel=entry.LAUNCHER,progress=log)
            send.assert_called_once()
            self.assertEqual(log.count(entry.TITLE_PROBE),1)

    def test_cn_probe_logo_rereads_are_bounded_and_abort_on_other_screens(self):
        hint,weak=classify(CN_LOGO),classify(CN_MENU)
        for other in (weak,Cue('idle'),Cue('auth'),Cue('review'),Cue('world'),Cue('enter',entry.TITLE_POINT)):
            def probe(identity,cue,layout,stop,refresh,**_):
                with patch('entry.recognize',side_effect=[weak,other,weak,hint]) as read:
                    self.assertFalse(refresh())
                    self.assertEqual(read.call_count,entry.TITLE_LOGO_READS if other==weak else 2)
                return 'changed'
            with (self.subTest(other=other),patch('entry.wake_background_title',return_value=True),
                  patch('entry.pressed',return_value=False),patch('entry._retry_background',side_effect=probe) as send):
                self.replay([(10,hint)]*35,background=True,channel=entry.LAUNCHER)
                send.assert_called_once()

    def test_cn_background_probe_rejects_changed_window_prompt_stop_and_auth(self):
        hint=classify(CN_LOGO)
        for replacement in (Cue('auth'),Cue('review'),classify(CN_MENU),Cue('enter',entry.TITLE_POINT),
                            Cue('world'),'window','stop'):
            def probe(identity,cue,layout,stop,refresh,**_):
                self.assertTrue(refresh())
                if replacement=='window':
                    with patch('entry.game_identity',return_value=(10,10,101.)):self.assertFalse(refresh())
                elif replacement=='stop':
                    with patch('entry.down',return_value=True):self.assertFalse(refresh())
                else:
                    with patch('entry.recognize',return_value=replacement):self.assertFalse(refresh())
                return 'changed'
            with (self.subTest(replacement=replacement),patch('entry.wake_background_title',return_value=True),
                  patch('entry.pressed',return_value=False),patch('entry._retry_background',side_effect=probe) as send):
                log=[]
                self.assertEqual(self.replay([(10,hint)]*35,background=True,channel=entry.LAUNCHER,progress=log),
                                 (entry.STOP,[],0))
                send.assert_called_once()
                self.assertNotIn(entry.TITLE_PROBE,log)

    def test_blank_title_probe_needs_verified_cn_background_and_fresh_stable_logo(self):
        from server_profile import ServerProfile
        hint=classify(CN_LOGO)
        title=[(10,hint)]*22
        menu=[(10,classify(CN_MENU))]*22
        for sequence,options in [(title,dict(channel=None)),(title,dict(background=None)),
                                 (title,dict(profile=ServerProfile(uid='1000000001'))),
                                 (title,dict(channel=entry.GLOBAL_LAUNCHER,profile=ServerProfile('global','EU'))),
                                 (title,dict(launch=False)),(title,dict(f8_after=5)),(menu,{}),
                                 (menu+[(10,hint)],{}),(title[:6]+[(10,Cue('auth'))]*2+title,{}),
                                 (title[:6]+[(10,Cue('loading'))]*2+title,{})]:
            with (self.subTest(last=sequence[-1],options=options),
                  patch('entry.wake_login_cursor',return_value=False),
                  patch('entry.wake_background_title',return_value=True),
                  patch('entry.pressed',return_value=False),patch('entry._retry_background') as send):
                args=dict(channel=entry.LAUNCHER,background=True)
                args.update(options)
                self.assertEqual(self.replay(sequence,**args)[1:],([],0))
                send.assert_not_called()
        for woke,busy in ((False,False),(True,True)):
            with (patch('entry.wake_background_title',return_value=woke),
                  patch('entry.pressed',return_value=busy),patch('entry._retry_background') as send):
                self.assertEqual(self.replay(title,background=True,channel=entry.LAUNCHER)[1:],([],0))
                send.assert_not_called()

    def test_caption_becomes_visible_before_grace_uses_normal_entry_only(self):
        hint=classify(CN_LOGO)
        caption=classify(CN_LOGO+[('CLICK TO START',640,509)])
        frames=[(10,hint)]*7+[(10,caption)]*2+[(10,hint)]*15+[(10,Cue('world'))]*12
        with (patch('entry.wake_background_title',return_value=True),patch('entry.pressed',return_value=False),
              patch('entry._retry_background') as probe):
            self.assertEqual(self.replay(frames,background=True,channel=entry.LAUNCHER),
                             (entry.READY,[(10,entry.TITLE_POINT)],0))
            probe.assert_not_called()

    def test_english_10041_bulletins_needs_full_menu_and_unobstructed_start(self):
        # English UI on the CN client. "New" is a separate badge above Bulletins.
        rows=[('New',1246,141),('Bulletins',1238,182),('Settings',1238,250),
              ('Log Out',1238,316),('Repair',1238,383),('Exit',1238,665),
              ('Version: 1.0.0.41',83,684)]
        start=[('CLICK TO START',640,509)]
        self.assertEqual(classify(rows),Cue('idle',stage='title_hint'))
        self.assertEqual(classify(rows+start),Cue('enter',entry.TITLE_POINT))
        for i in range(1,len(rows)):
            self.assertNotEqual(classify(rows[:i]+rows[i+1:]+start).kind,'enter')
        for text in ('Downloading', 'Voice Pack', 'Confirm', 'Select Server', 'Retry'):
            with self.subTest(text=text):
                blocked=classify(rows+start+[(text,644,355)])
                self.assertFalse(blocked.point)
                self.assertFalse(blocked.stage=='title_hint')
        self.assertFalse(classify(rows+[('CLICK START',640,509)]).point)

    def test_title_wake_never_uses_unstable_or_obstructed_menu(self):
        menu=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
              ('退出',1238,664),('版本号:1.0.0.36',84,682)]
        hint=(10,classify(menu))
        with (patch('entry.wake_login_cursor',return_value=False) as physical,
              patch('entry.wake_background_title',return_value=True) as local):
            for bg in (True,None):
                for fault in ('验证码','选择大区','用户协议','支付','购买','Create Character',
                              'Confirm Order','CLICK START','Other popup'):
                    rows=[hint,(10,classify(menu+[(fault,640,509)]))]*4
                    self.assertFalse(self.replay(rows,background=bg)[1],fault)
                for options in (dict(launch=False),dict(denied=True),dict(f8_after=1),
                                dict(retry_game=(10,10,100.))):
                    self.assertFalse(self.replay([hint]*8,background=bg,**options)[1])
            local.assert_not_called()
            physical.assert_not_called()

    def test_international_layout_requires_complete_sidebar_and_no_account_dialog(self):
        labels=[('Notices',1221,181),('Settings',1218,248),('Log Out',1228,314),
                ('Repair',1230,380),('Exit',1236,664),('Version 1.0.0.36',109,682)]
        self.assertEqual(classify(labels),Cue('idle',stage='title_hint'))
        caption=[('CLICK TO START',640,509)]
        self.assertEqual(classify(labels+caption),Cue('enter',(640,509)))
        for i in range(len(labels)):
            self.assertFalse(classify(labels[:i]+labels[i+1:]+caption).point)
        for label in ('Purchase','Confirm','Switch Account','Select Server','Loading','選擇伺服器','Sign In'):
            cue=classify(labels+caption+[(label,640,300)])
            self.assertFalse(cue.point or cue.stage=='title_hint',label)

    def test_global_split_sidebar_and_local_caption_never_mix_partial_reads(self):
        menu=[('Announcements',1159,181),('Settings',1218,248),('Log',1202,314),('Out',1244,316),
              ('Repair',1230,380),('Exit',1236,664),('Ver.',51,682),('1.0.0.36',128,681)]
        self.assertEqual(classify(menu),Cue('idle',stage='title_hint'))
        partial=[('CLICK',555,510),('START',709,510)]
        local=Mock(return_value=[('CLICK TO START',644,510)])
        self.assertEqual(classify(menu+partial,read_title=local),Cue('enter',(640,509)))
        local.return_value=[('TO',640,508)]
        self.assertEqual(classify(menu+partial,read_title=local),Cue('idle'))
        for changed in (menu[:3]+[('Out',1239,326)]+menu[4:],menu[:-1],menu+[menu[0]],
                        menu+[('CLICK',530,491),('TO START',701,527)]):
            cue=classify(changed)
            self.assertFalse(cue.point or cue.stage=='title_hint')
        reader=Mock()
        img=np.zeros((720,1280,3),np.uint8)
        for extra in ('Something else','Verify now','Password','OTP','Claim','Top-up','Choose a Region'):
            reader.words.side_effect=[[(extra,612,345)],menu+[('CLICK TO START',641,510)]]
            cue=entry.recognize(img,False,reader)
            self.assertFalse(cue.point or cue.stage=='title_hint',extra)

    def test_english_login_and_character_handoff_requires_new_title_frames(self):
        from server_profile import ServerProfile
        profile=ServerProfile('global','EU')
        menu=[('Notices',1221,181),('Settings',1218,248),('Log Out',1228,314),
              ('Repair',1230,380),('Exit',1236,664),('Version 1.0.0.36',109,682)]
        hint=classify(menu)
        title=classify(menu+[('CLICK TO START',640,509)])
        for text in ('Create your character','Enter your name','角色命名','选择角色'):
            cue=classify(menu+[(text,545,273)])
            self.assertEqual((cue.kind,cue.stage),('auth','character'))
            self.assertFalse(cue.point)
        for text in ('Password','SMS Code','Sign-in','Privacy Policy','Verify now','2FA','Choose your server'):
            cue=classify(menu+[(text,266,520),('CLICK TO START',640,509)])
            self.assertIn(cue.kind,entry.LOGIN_HINTS.keys()|{'review'})
            self.assertFalse(cue.point)
        progress=[]
        sequence=[(10,classify([('Enter your name',640,350)]))]*2+[(10,hint)]*6
        with patch('entry.wake_background_title',return_value=True) as wake:
            events=self.replay(sequence+[(10,title)],profile=profile,background=True,progress=progress)[1]
            self.assertEqual(events,[])
            self.assertIn(entry.CHARACTER,progress)
            self.assertIn(entry.TITLE_WAIT,progress)
            wake.assert_called_once()
            wake.reset_mock()
            events=self.replay(sequence+[(10,title)]*2,profile=profile,background=True)[1]
            self.assertEqual(events,[(10,(640,509))])
            wake.assert_called_once()

    def test_wake_message_never_takes_focus_moves_desktop_cursor_or_clicks(self):
        client=(10,11,123.)
        layout=entry.Viewport(1080,1920)
        for case in ('sent','reused','front','resized','f8','denied','busy'):
            with self.subTest(case=case),patch('entry.w') as win,patch('entry.win32api') as api, \
                 patch('entry.is_game',return_value=True),patch('entry.locate',return_value=10), \
                 patch('entry.game_identity',return_value=(10,11,999.) if case=='reused' else client), \
                 patch('entry.pressed',return_value=case=='busy'),patch('entry.down',return_value=case=='f8'), \
                 patch('entry.read_only',return_value=case=='denied'), \
                 patch('entry.win32process.GetWindowThreadProcessId',return_value=(90,11)), \
                 patch('entry._attack_app_state',return_value=True) as active:
                win.GetClientRect.return_value=(0,0,1920,900 if case=='resized' else 1080)
                win.IsIconic.return_value=False
                win.IsWindowEnabled.return_value=True
                win.GetForegroundWindow.return_value=10 if case=='front' else 99
                stop=Mock(is_set=lambda:False,wait=lambda _:False)
                self.assertEqual(entry.wake_background_title(client,layout,stop),case=='sent')
                if case=='sent':
                    self.assertEqual([c.args for c in active.call_args_list],[(10,(90,11),True),(10,(90,11),False)])
                    self.assertEqual(win.PostMessage.call_count,1)
                    self.assertEqual(win.PostMessage.call_args.args[:3],(10,entry.wc.WM_MOUSEMOVE,0))
                else:
                    win.PostMessage.assert_not_called()
                    active.assert_not_called()
                win.SetForegroundWindow.assert_not_called()
                api.SetCursorPos.assert_not_called()
                api.mouse_event.assert_not_called()

    def test_background_title_drops_wake_on_focus_change_stop_or_wrong_pid(self):
        layout=entry.Viewport(1080,1920)
        for case in ('focus','stop','pid','unavailable'):
            with (self.subTest(case=case),patch('entry.w') as win,patch('entry.win32api') as api,
                  patch('entry.is_game',return_value=True),patch('entry.locate',return_value=10),
                  patch('entry.game_identity',return_value=(10,11,123.)),
                  patch('entry.pressed',return_value=False),patch('entry.down',return_value=False),
                  patch('entry.read_only',return_value=False),
                  patch('entry.win32process.GetWindowThreadProcessId',return_value=(90,22 if case=='pid' else 11)),
                  patch('entry._attack_app_state',return_value=case!='unavailable') as active):
                win.GetClientRect.return_value=(0,0,1920,1080)
                win.IsIconic.return_value=False
                win.IsWindowEnabled.return_value=True
                win.GetForegroundWindow.return_value=99
                def delay(seconds):
                    if case=='focus':win.GetForegroundWindow.return_value=10
                    return case=='stop'
                stop=Mock(is_set=lambda:False,wait=delay)
                self.assertFalse(entry.wake_background_title((10,11,123.),layout,stop))
                self.assertEqual([c.args[-1] for c in active.call_args_list],
                                 [] if case=='pid' else [True] if case=='unavailable' else [True,False])
                win.PostMessage.assert_not_called()
                win.SetForegroundWindow.assert_not_called()
                api.SetCursorPos.assert_not_called()

    def test_visible_foreground_title_posts_only_move_to_same_verified_client(self):
        client=(10,11,123.)
        layout=entry.Viewport(1080,1920)
        for case in ('sent','hidden','inactive','focus_changed','reused','busy','denied','f8','resized','stop'):
            with (self.subTest(case=case),patch('entry.w') as win,patch('entry.win32api') as api,
                  patch('entry.is_game',return_value=True),patch('entry.locate',return_value=10),
                  patch('entry.game_identity',side_effect=[client,(10,11,999.) if case=='reused' else client]),
                  patch('entry.pressed',return_value=case=='busy'),patch('entry.down',return_value=case=='f8'),
                  patch('entry.read_only',return_value=case=='denied')):
                win.GetClientRect.return_value=(0,0,1920,900 if case=='resized' else 1080)
                win.IsIconic.return_value=False
                win.IsWindowEnabled.return_value=True
                win.GetCursorInfo.return_value=(int(case!='hidden'),77,(315,211))
                win.GetForegroundWindow.side_effect=[99 if case=='inactive' else 10,99 if case=='focus_changed' else 10]
                stop=Mock(is_set=lambda:case=='stop',wait=lambda _:False)
                self.assertEqual(entry.wake_background_title(client,layout,stop,foreground=True),case=='sent')
                if case=='sent':
                    x,y=entry.client_point(layout,(1286,1018))
                    win.PostMessage.assert_called_once_with(10,entry.wc.WM_MOUSEMOVE,0,(y<<16)|x)
                else:win.PostMessage.assert_not_called()
                win.SetForegroundWindow.assert_not_called()
                api.SetCursorPos.assert_not_called()
                api.mouse_event.assert_not_called()

    def test_binding_reacquires_two_samples_after_uid_fade_only_on_same_window(self):
        from server_profile import ServerProfile
        uid='1000000001'
        profile=ServerProfile('global','Asia',uid=uid)
        for kind in ('world','resume'):
            frames=[(10,Cue(kind))]*24
            for samples in (['',uid,uid],[uid,'',uid,uid],['','',uid,uid]):
                with self.subTest(kind=kind,samples=samples):
                    progress=[]
                    result=self.replay(frames,profile=profile,uid=samples,monthly=False,progress=progress)
                    self.assertEqual(result,(entry.READY,[],0))
                    self.assertTrue(any('UID' in text for text in progress))
            for samples in (['1000000002','',uid,uid],[uid,'1000000002',uid,uid]):
                message,clicks,restarts=self.replay(frames,uid=samples,profile=profile,monthly=False)
                self.assertIn('不符',message)
                self.assertEqual((clicks,restarts),([],0))
            for changed,stop_at in ((frames[:4]+[(12,Cue(kind))]*20,None),(frames,4)):
                message,clicks,restarts=self.replay(changed,profile=profile,uid=['',uid,uid],
                                                   monthly=False,f8_after=stop_at)
                self.assertNotEqual(message,entry.READY)
                self.assertEqual((clicks,restarts),([],0))

    def test_pinned_daily_requires_two_uid_reads_before_resume_or_world(self):
        from server_profile import ServerProfile
        uid='1000000001'
        other='1000000002'
        profile=ServerProfile('global','Asia',uid=uid)
        for kind in ('world','resume','monthly'):
            frames=[(10,Cue(kind))]*12
            for bad in ('',other,[uid,other]):
                msg,events,count=self.replay(frames,uid=bad,profile=profile)
                self.assertIn('UID',msg)
                self.assertEqual((events,count),([],0))
        for kind in ('world','resume'):
            self.assertEqual(self.replay([(10,Cue(kind))]*12,uid=uid,profile=profile,monthly=False),
                             (entry.READY,[],0))

    def test_global_monthly_receipt_requires_verified_uid_and_is_scoped(self):
        from server_profile import ServerProfile
        profile=ServerProfile('global','EU')
        uid='1000000001'
        frames=[(11,Cue('monthly',(640,565),'28'))]*3+[(11,Cue('world'))]*4
        ledger=entry.monthly_ledger
        with tempfile.TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            self.assertEqual(self.replay(frames,profile=profile)[1],[])
            self.assertEqual(self.replay(frames,uid=uid,profile=profile),(entry.READY,[(11,(640,565))],0))
            self.assertFalse(ledger.needs_check(uid,profile))
            self.assertTrue(ledger.needs_check(uid))

    def test_running_wrong_channel_never_clicks(self):
        trace=[(11,Cue('monthly',(640,565),'28'))]*3
        msg,events,count=self.replay(trace,channel=entry.GLOBAL_LAUNCHER)
        self.assertIn('客户端与区服配置不符',msg)
        self.assertEqual((events,count),([],0))

    def test_stale_setting_never_silently_launches_another_channel(self):
        with patch('entry.discover') as discover:
            result,events,count=self.replay([(0,None)]*4,valid_path=False)
            self.assertIn('启动器无效',result)
            self.assertEqual((events,count),([],0))
            discover.assert_not_called()
            self.assertEqual(self.replay([(10,Cue('world'))]*12,valid_path=False),(entry.READY,[],0))

    def test_visible_launcher_is_reused(self):
        trace=[(10,classify(UPDATE))]*4+[(1,classify(LAUNCH,True))]*14+[(12,Cue('world'))]*10
        result,events,count=self.replay(trace)
        self.assertIn('已进入大世界',result)
        self.assertEqual(events,[(10,(642,474)),(1,(1100,575))])
        self.assertEqual(count,0)

    def test_pending_monthly_after_several_seconds_of_world(self):
        title=(11,classify(TITLE))
        world=(11,Cue('world'))
        reward=(11,classify([('点击空白处继续',640,667)]))
        trace=[title]*3+[(11,Cue('loading'))]*2+[world]*4
        self.assertEqual(self.replay(trace+[reward]*2+[world]*2),
                         (entry.READY,[(11,(642,575)),(11,(640,667))],0))
        self.assertEqual(self.replay(trace+[(11,Cue('idle'))]+[world]*4)[0],entry.STOP)
        self.assertEqual(self.replay(trace+[world]*5),(entry.READY,[(11,(642,575))],0))
        self.assertEqual(self.replay(trace+[reward]*2+[world]*2,monthly=False),
                         (entry.READY,[(11,(642,575)),(11,(640,667))],0))
        self.assertEqual(self.replay([(11,Cue('resume'))]*3),(entry.READY,[],0))

    def test_wait_for_closed_clients_and_update_restart(self):
        overlap=[(0,None)]*6
        launch=[(1,classify(LAUNCH,True))]*3
        trace=overlap+launch+[(10,Cue('resources'))]*25+[(10,classify(UPDATE))]*3
        trace+=[(0,None)]+[(11,Cue('loading'))]*3+[(11,classify(TITLE))]*2+[(11,Cue('world'))]*4
        self.assertEqual(self.replay(trace,overlap=6,step=12),
                         (entry.READY,[(1,(1100,575)),(10,(642,474)),(11,(642,575))],0))
        result,events,count=self.replay(trace,overlap=6,multiple=True)
        self.assertIn('多个游戏窗口',result)
        self.assertEqual((events,count),([],0))
        result,events,count=self.replay(trace,overlap=12,step=12)
        self.assertIn('未退出',result)
        self.assertEqual((events,count),([],0))

    def test_sole_game_rejects_newer_client_and_minimized_window(self):
        with patch('entry.locate',return_value=22),patch('entry.owner',side_effect=lambda h:(h,h)), \
                patch('entry.psutil.Process') as process,patch('entry.w') as windows:
            times={21:50,22:60}
            windows.error=OSError
            process.side_effect=lambda pid:Mock(create_time=lambda:times[pid])
            windows.EnumWindows.side_effect=lambda add,_:[add(h,None) for h in (21,22)]
            windows.GetClassName.return_value='UnrealWindow'
            self.assertIsNone(entry.sole_current_game({21,22}))
            windows.GetClassName.return_value='HiddenHelper'
            self.assertEqual(entry.sole_current_game({21,22}),(22,22,60))
            times[21]=70
            self.assertIsNone(entry.sole_current_game({21,22}))
            process.side_effect=entry.psutil.AccessDenied(21)
            self.assertIsNone(entry.sole_current_game({21,22}))

    def test_windowless_old_process_allows_only_verified_world(self):
        self.assertEqual(self.replay([(22,Cue('world'))]*12,overlap=12,sole=(22,22,50)),
                         (entry.READY,[],0))
        for cue,sole in ((classify(TITLE),(22,22,50)),(Cue('world'),None),(Cue('world'),(21,21,50))):
            result,events,n=self.replay([(22,cue)]*12,overlap=12,sole=sole,step=10)
            self.assertIn('未退出',result)
            self.assertEqual((events,n),([],0))

    def test_missing_frames_expire_without_click_or_relaunch(self):
        trace=[(10,Cue('world'))]*42
        progress=[]
        result=self.replay(trace,step=10,background=True,missing_frames=len(trace),progress=progress)
        self.assertEqual(result,(entry.ENTRY_TIMEOUT,[],0))
        self.assertIn('等待有效窗口画面',progress)
        # Recovery inside the grace period should still accept the world.
        self.assertEqual(self.replay(trace,step=10,background=True,missing_frames=30),
                         (entry.READY,[],0))

    def test_long_loading_becomes_read_only(self):
        trace=[(10,classify(TITLE))]*3+[(10,Cue('loading'))]*15
        self.assertEqual(self.replay(trace+[(10,Cue('world'))]*2,step=22)[0],entry.READY)
        result,events,_=self.replay(trace+[(10,Cue('loading'))]*48,step=22)
        self.assertEqual(result,entry.STOP)
        self.assertEqual(events,[(10,(642,575))])
        result,events,_=self.replay(trace+[(10,Cue('loading'))]*48+[(10,Cue('world'))]*6,step=22)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,(642,575))])

    def test_auto_restart_and_auth(self):
        trace=[(10,classify(UPDATE))]*4+[(0,None)]*2+[(11,Cue('auth'))]*2
        result,events,count=self.replay(trace)
        self.assertEqual(result,entry.STOP)  # trace ended while waiting for manual login
        self.assertEqual(events,[(10,(642,474))])
        self.assertEqual(count,0)
        self.assertEqual(self.replay(trace,denied=True),(entry.PERMISSION,[],0))
        result,events,count=self.replay(trace[:6]+[(11,classify(UPDATE))]*4)
        self.assertIn('重复重启',result)
        self.assertEqual(len(events),1)
        self.assertEqual(count,0)

    def test_background_monthly_and_login_rewards_resume_without_resetting_click_limits(self):
        for cue in (Cue('monthly',(640,564),'25'),Cue('monthly_close',(640,564),'25'),
                    Cue('reward',(640,632))):
            progress=[]
            frames=[(10,cue)]*46+[(10,Cue('world'))]*14
            result,events,launches=self.replay(frames,background=True,progress=progress)
            self.assertEqual((result,events,launches),(entry.READY,[(10,cue.point)]*2,0))
            messages=[msg for msg in progress if '秒后自动继续' in msg]
            for msg,seconds in zip(messages[:3],(3,5,8)):
                self.assertIn(f'{seconds} 秒后自动继续',msg)
            self.assertGreaterEqual(len(messages),3)

    def test_monthly_pause_stop_and_window_replacement_never_handoff(self):
        card=Cue('monthly',(640,564),'25')
        frames=[(10,card)]*17
        with patch('entry.monthly_ledger.mark') as mark:
            result,events,launches=self.replay(frames+[(10,Cue('world'))]*12,background=True,f8_after=14)
            self.assertEqual((result,events,launches),(entry.STOP,[(10,card.point)]*2,0))
            result,events,launches=self.replay(frames+[(11,Cue('world'))]*12,background=True)
            self.assertIn('窗口已变化',result)
            self.assertEqual((events,launches),([(10,card.point)]*2,0))
            mark.assert_not_called()

    def test_watch_expiration_never_restarts_or_repeats_title(self):
        frames=[(10,classify(TITLE))]*3+[(10,Cue('idle'))]*14+[(10,classify(TITLE))]*6
        result,events,launches=self.replay(frames+[(10,Cue('world'))]*6,step=21,background=True)
        self.assertEqual((result,events,launches),(entry.READY,[(10,(642,575))],0))

    def test_title_timeout_is_bounded_and_only_accepts_world_during_grace(self):
        for rows in (CN_MENU,CN_LOGO):
            with (self.subTest(has_logo=rows==CN_LOGO),patch('entry.wake_background_title',return_value=True),
                  patch('entry.pressed',return_value=False),patch('entry._retry_background',return_value='sent') as probe):
                log=[]
                frames=[(10,classify(rows))]*510
                result=self.replay(frames,background=True,channel=entry.LAUNCHER,step=1,progress=log)
                self.assertEqual(result,(entry.TITLE_TIMEOUT,[],0))
                self.assertEqual(probe.call_count,int(rows==CN_LOGO))
                waiting=[msg for msg in log if msg.startswith('标题页超时')]
                self.assertEqual(len(waiting),entry.TITLE_RECHECK_LIMIT)
                self.assertIn('（5/5）',waiting[-1])
                self.assertFalse(any('自动继续' in msg for msg in waiting))
        with patch('entry.wake_background_title',return_value=True),patch('entry._retry_background') as probe:
            # A button showing up only after expiry cannot restart the input budget.
            base=[(10,classify(CN_MENU))]*301+[(10,Cue('enter',entry.TITLE_POINT))]*9
            self.assertEqual(self.replay(base+[(10,Cue('world'))]*16,background=True,step=1),
                             (entry.READY,[],0))
            probe.assert_not_called()

    def test_entry_timeout_bounds_unreadable_frames_and_loading(self):
        for cue in (Cue('idle'),Cue('loading'),Cue('resources')):
            with self.subTest(cue=cue):
                self.assertEqual(self.replay([(10,cue)]*180,step=10,background=True),
                                 (entry.ENTRY_TIMEOUT,[],0))

    def test_update_wait_keeps_original_window_and_never_restarts(self):
        update=(10,classify(UPDATE))
        frames=[update]*12
        result,events,launches=self.replay(frames+[(10,Cue('world'))]*6,background=True,step=15)
        self.assertEqual((result,events,launches),(entry.READY,[(10,update[1].point)],0))
        result,events,launches=self.replay(frames+[(11,Cue('world'))]*6,background=True,step=15)
        self.assertIn('窗口已变化',result)
        self.assertEqual((events,launches),([(10,update[1].point)],0))

    def test_background_update_confirm_retries_once_when_old_client_stays(self):
        trace=[(10,classify(UPDATE))]*14+[(11,Cue('world'))]*14
        result,events,count=self.replay(trace,background=True)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,(642,474)),(10,(642,474))])
        self.assertEqual(count,0)

    def test_background_update_confirm_requires_the_same_button(self):
        shifted=Cue('confirm',(642,500))
        trace=[(10,classify(UPDATE))]*5+[(10,shifted)]*6+[(11,Cue('world'))]*14
        result,events,count=self.replay(trace,background=True)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,(642,474))])

    def test_background_update_confirm_does_not_retry_before_five_seconds(self):
        trace=[(10,classify(UPDATE))]*4+[(11,Cue('world'))]*14
        result,events,count=self.replay(trace,background=True)
        self.assertEqual(events,[(10,(642,474))])

    def test_update_retry_never_sent_after_f8_on_foreground_or_different_prompt(self):
        prompt=(10,classify(UPDATE))
        for label in ('购买','取消','消耗体力','是否继续'):
            self.assertFalse(classify(UPDATE+[(label,610,372)]).point)
        for trace,kw in [([prompt]*17,dict(background=True,f8_after=4)),([prompt]*17,{}),
                         ([prompt]*5+[(10,Cue('auth'))]*10,dict(background=True))]:
            self.assertEqual(self.replay(trace,**kw)[1],[(10,(642,474))])

    def test_unverified_saved_login_has_no_action(self):
        for label in ('一键登录','键登录'):
            rows=[(label,640,454),('登录其他账号',640,494)]
            self.assertEqual(classify(rows+TITLE),Cue('saved_login'))
            self.assertEqual(classify(rows+[('短信验证码',640,315)]),Cue('auth'))
            self.assertFalse(classify(rows+[('用户协议',640,319)]).point)
        self.assertEqual(classify([('连接中',644,104)]+TITLE),Cue('connecting'))

    def test_running_only_never_opens_reuses_or_clicks_a_launcher(self):
        opts=dict(running_game_only=True,background=True)
        with patch('entry.resolve_launcher',side_effect=AssertionError('unexpected launcher lookup')):
            for h in (0,1):
                for launch in (True,False):
                    frames=[(h,classify(LAUNCH,True))]*4
                    self.assertEqual(self.replay(frames,launch=launch,**opts),(entry.RUNNING_REQUIRED,[],0))
            self.assertEqual(self.replay([(0,None)]*5,starting=2,**opts),(entry.RUNNING_REQUIRED,[],0))
            self.assertEqual(self.replay([(10,classify(UPDATE))]*4,**opts),(entry.MANUAL_RESTART,[],0))
            trace=[(0,None)]*3+[(10,classify(TITLE))]*3+[(10,Cue('world'))]*12
            self.assertEqual(self.replay(trace,starting=3,**opts),(entry.READY,[(10,(642,575))],0))
            self.assertEqual(self.replay(trace[3:],launch=False,**opts),(entry.READY,[],0))

    def test_running_or_starting_game_never_needs_launcher(self):
        with patch('entry.official',side_effect=AssertionError('unexpected launcher lookup')):
            for delay in (0,5):
                frames=[(0,None)]*delay+[(10,Cue('world'))]*12
                self.assertEqual(self.replay(frames,starting=delay,background=True),(entry.READY,[],0))

    def test_saved_login_only_for_same_verified_account(self):
        login=classify(SAVED)
        self.assertEqual((login.kind,login.point),('saved_login',(640,454)))
        self.assertNotIn(SAVED[0][0],repr(login))
        self.assertFalse(classify(SAVED,True).point)
        for rows in (SAVED[:-1],SAVED[1:],SAVED+[SAVED[0]],[(SAVED[0][0],350,331)]+SAVED[1:]):
            self.assertFalse(classify(rows).point)
        for label in ('账号密码','验证码','同意协议','用户协议','注册','取消','确认','提示','是否切换账号',
                      'Switch Account','Purchase','Confirm','Accept','Privacy','Use 60','Cancel'):
            self.assertFalse(classify(SAVED+[(label,639,560)]).point)
        other=classify([('139****0000',530,325)]+SAVED[1:])
        self.assertFalse(login.matches(other))
        for frames in ([(10,login),(10,other)],[(10,login),(11,login)]):
            self.assertEqual(self.replay(frames,background=True)[1],[])
        self.assertEqual(self.replay([(10,login)]*8,background=True,launch=False)[1],[])

    def test_saved_login_verification_outside_panel(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        for y in (380,576):
            reader.words.side_effect=[SAVED,SAVED+[('短信验证码',640,y)]]
            self.assertEqual(entry.recognize(img,False,reader),Cue('auth'))
        reader.words.side_effect=[SAVED,[('139****0000',530,325)]+SAVED[1:]]
        self.assertFalse(entry.recognize(img,False,reader).point)

    def test_cold_start_saved_login_and_enter_once(self):
        trace=[(0,None)]+[(1,classify(LAUNCH,True))]*3+[(10,classify(SAVED))]*5
        trace+=[(10,classify(TITLE))]*2+[(10,Cue('loading'))]*3+[(10,Cue('world'))]*12
        with patch('entry.Entry.login_required') as signal:
            self.assertEqual(self.replay(trace,background=True),
                             (entry.READY,[(1,(1100,575)),(10,(640,454)),(10,(642,575))],1))
            signal.emit.assert_not_called()

    def test_stuck_login_alerts_once_then_resumes_after_manual_action(self):
        login=(10,classify(SAVED))
        trace=[login]*14+[(10,Cue('auth'))]*10+[login]*3
        trace+=[(10,classify(TITLE))]*3+[(10,Cue('world'))]*12
        with patch('entry.Entry.login_required') as signal:
            self.assertEqual(self.replay(trace,background=True),
                             (entry.READY,[(10,(640,454)),(10,(642,575))],0))
            signal.emit.assert_called_once()

    def test_monthly_disabled_stops_only_on_blocking_cards(self):
        for kind in entry.CARDS:
            frames=[(11,Cue(kind,(640,566),'28'))]*3
            result,events,_=self.replay(frames,monthly=False)
            self.assertEqual(result,entry.MONTHLY_DISABLED)
            self.assertFalse(events)
        world=[(11,Cue('world'))]*3
        self.assertEqual(self.replay(world,monthly=False),(entry.READY,[],0))
        reward=[(11,Cue('reward',(640,667)))]*3
        self.assertEqual(self.replay(reward+world,monthly=False),(entry.READY,[(11,(640,667))],0))
        manual=[(11,Cue('auth'))]*3+world+reward+world
        self.assertEqual(self.replay(manual,monthly=False),(entry.READY,[(11,(640,667))],0))

    def test_monthly_receipt_is_per_uid_and_requires_world(self):
        card=[(11,Cue('monthly',(640,565),'28'))]*3
        close=[(11,Cue('monthly_close',(640,566),'28'))]*3
        world=[(11,Cue('world'))]*3
        a,b='1000000001','1000000002'
        ledger=entry.monthly_ledger
        with tempfile.TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            self.replay(card,uid=a)
            self.assertTrue(ledger.needs_check(a))
            self.assertEqual(self.replay(card+close+world,uid=a),
                             (entry.READY,[(11,(640,565)),(11,(640,566))],0))
            self.assertFalse(ledger.needs_check(a))
            self.assertTrue(ledger.needs_check(b))
            self.assertEqual(self.replay(world,uid=a)[0],entry.READY)
            self.assertEqual(self.replay(world,uid=b)[0],entry.STOP)
            self.assertEqual(self.replay(card,uid=a),(entry.MONTHLY_RECORDED,[],0))
            self.assertEqual(self.replay(close+world,uid=a)[0],entry.READY)
            self.assertEqual(self.replay(card+world,uid=b)[1],[(11,(640,565))])
            # The post-login grace still covers a delayed non-card reward.
            trace=[(11,Cue('loading'))]*3+world+[(11,Cue('reward',(640,667)))]*2+world
            self.assertEqual(self.replay(trace,uid=a),(entry.READY,[(11,(640,667))],0))

    def test_unknown_or_changed_account_does_not_seed_receipt(self):
        card=[(11,Cue('monthly',(640,565),'28'))]*3
        world=[(11,Cue('world'))]*3
        ledger=entry.monthly_ledger
        with tempfile.TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            self.assertEqual(self.replay(card+world)[0],entry.READY)
            self.assertEqual(self.replay(world)[0],entry.STOP)
            self.assertIn('未记账',self.replay(card+world,uid=['1000000001']*2+['1000000002']*2)[0])
            self.assertFalse(list(Path(d).iterdir()))

    def test_monthly_claim_needs_both_anchors(self):
        claim=('点击领取',641,566)
        for days,value in [('剩余天数：28','28'),('剩余天数:1','1'),('剩余天数：115天','115')]:
            title=(days,656,202)
            self.assertEqual(classify([title,claim]),Cue('monthly',(641,566),value))
            for bad in ('支付','订阅','是否','确认','用户协议','验证码','购买','充值','点击空白处继续','点击领取'):
                self.assertFalse(classify([title,claim,(bad,600,310)]).point)
            self.assertFalse(classify([title]).point)
            self.assertFalse(classify([title,('点击领取',890,567)]).point)
        self.assertFalse(classify([claim]).point)
        self.assertFalse(classify([('剩余天数:28',100,650),claim]).point)

    def test_wait_for_account_then_monthly_before_world(self):
        title=(10,classify(TITLE))
        card=(10,classify([('剩余天数：28',656,202),('点击领取',640,565)]))
        # Manual input takes longer than both the click (150 s) and launch (300 s) timeouts.
        frames=[title]*2+[(10,Cue('saved_login'))]*165+[(10,Cue('auth'))]*2
        frames+=[(10,Cue('idle'))]*2+[title]*2+[(10,Cue('connecting'))]*2
        frames+=[(10,Cue('loading'))]*2+[card]*2+[(10,Cue('reward',(640,665)))]*2+[(10,Cue('world'))]*2
        with patch('entry.Entry.login_required') as signal:
            result,events,_=self.replay(frames,background=True,step=2)
            signal.emit.assert_called_once()
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,(642,575))]*2+[(10,(640,565)),(10,(640,665))])
        result,events,_=self.replay([card]*18,background=True)
        self.assertEqual(result,entry.STOP)
        self.assertEqual(events,[(10,(640,565))]*2)
        for change in [(10,Cue('idle')),(10,Cue('world')),(10,Cue('saved_login')),
                       (11,card[1]),(10,Cue('monthly',(640,565),'27'))]:
            trace=[card]*2+[change]+[card]*12
            self.assertEqual(self.replay(trace,background=True)[1],[(10,(640,565))])
        self.assertEqual(self.replay([card]*14)[1],[(10,(640,565))])
        self.assertEqual(self.replay([card]+[(10,Cue('world'))]*10,background=True)[1],[])

    def test_monthly_reward_card_needs_its_own_click(self):
        days=('剩余天数:28',658,202)
        footer=('点击空白区域关闭',640,566)
        claim=classify([days,('点击领取',640,565)])
        close=classify([days,footer])
        self.assertEqual(close,Cue('monthly_close',(640,566),'28'))
        world=[(10,Cue('world'))]*3
        display=[(10,close)]*2
        for start in ([],[(10,claim)]*2):
            result,events,_=self.replay(start+display+world,background=True)
            self.assertEqual(result,entry.READY)
            self.assertEqual(events,([(10,claim.point)] if start else [])+[(10,close.point)])
        # Stable card, same days, same button area. Never click just for an
        # isolated close string, a paid prompt, or a changing overlay.
        self.assertFalse(claim.matches(close))
        self.assertFalse(close.matches(Cue('monthly_close',close.point,'29')))
        for rows in ([footer],[days,('点击空白区域关闭',100,120)],[days,footer,('购买',700,380)],
                     [days,footer,('点击领取',640,565)],[days,footer,footer]):
            self.assertFalse(classify(rows).point)
        result,events,_=self.replay(display*10,background=True)
        self.assertEqual(result,entry.STOP)
        self.assertEqual(events,[(10,close.point)]*2)
        result,events,_=self.replay([(10,claim)]*4+display*9,background=True)
        self.assertEqual(events,[(10,claim.point)]*2+[(10,close.point)]*2)

    def test_monthly_claim_retry_does_not_block_the_close_retry(self):
        days=('剩余天数:28',658,202)
        claim=classify([days,('点击领取',640,565)])
        close=classify([days,('点击空白区域关闭',640,566)])
        trace=[(10,claim)]*4+[(10,close)]*6+[(10,Cue('world'))]*3
        result,events,_=self.replay(trace,background=True,step=1.3)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,claim.point)]*2+[(10,close.point)]*2)

    def test_background_launcher_title_and_monthly(self):
        frames=[(1,classify(LAUNCH,True))]*3+[(10,classify(TITLE))]*3
        frames+=[(10,Cue('loading'))]*2+[(10,Cue('reward',(640,632)))]*2+[(10,Cue('world'))]*3
        result,events,_=self.replay(frames,background=True)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(1,(1100,575)),(10,(642,575)),(10,(640,632))])
        self.assertEqual(self.replay(frames,background=False)[1],[])

    def test_title_retry_only_while_unchanged(self):
        title=[(10,classify(TITLE))]
        world=[(10,Cue('world'))]*10
        connecting=[(10,Cue('connecting'))]*6
        for trace,count in [(title*14,2),(title*4,1),(title*3+[(10,Cue('loading'))]*2+title*8,1),
                            (title*3+connecting+title*3,1),(title*3+connecting+title*14,2),
                            (title*3+connecting+[(10,Cue('resources'))]*2+title*8,1),
                            (title*3+[(10,Cue('enter',(670,606)))]*9,1)]:
            result,events,_=self.replay(trace+world,background=True)
            self.assertEqual(result,entry.READY)
            self.assertEqual(events,[(10,(642,575))]*count)

    def test_title_retry_requires_a_fresh_capture_and_the_same_game_instance(self):
        frames=[(10,classify(TITLE))]*14+[(10,Cue('world'))]*10
        for fault in ('slow_ocr','changed_window','reused_handle','stop'):
            def probe(refresh):
                with ExitStack() as stack:
                    if fault=='slow_ocr':
                        stack.enter_context(patch('entry.time.monotonic',side_effect=[1.,2.31]))
                    elif fault=='changed_window':
                        stack.enter_context(patch('entry.locate',return_value=20))
                    elif fault=='reused_handle':
                        stack.enter_context(patch('entry.game_identity',return_value=(10,10,200.)))
                    else:stack.enter_context(patch('entry.down',return_value=True))
                    return refresh()
            with self.subTest(fault=fault):
                result,events,_=self.replay(frames,background=True,retry_probe=probe)
                self.assertEqual(result,entry.READY)
                self.assertEqual(events,[(10,(642,575))])

    def test_retry_counts_capture_time_for_update_and_both_monthly_buttons(self):
        for cue in (classify(UPDATE),Cue('monthly',(640,565),'28'),Cue('monthly_close',(640,566),'28')):
            after=11 if cue.kind=='confirm' else 10
            frames=[(10,cue)]*14+[(after,Cue('world'))]*14
            for delay,expected in ((.2,2),(1.4,1)):
                with self.subTest(button=cue.kind,delay=delay):
                    seen=[]
                    def probe(refresh):
                        timer=[entry.time.monotonic()]
                        camera=entry.Capture.return_value
                        frame=camera.grab.return_value
                        def grab(_):
                            seen.append(cue.kind)
                            timer[0]+=delay
                            return frame
                        with (patch.object(camera,'grab',side_effect=grab),
                              patch.object(entry.time,'monotonic',side_effect=lambda:timer[0])):
                            return refresh()
                    _,events,_=self.replay(frames,background=True,retry_probe=probe)
                    self.assertEqual(seen,[cue.kind])
                    self.assertEqual(events,[(10,cue.point)]*expected)

    def test_background_login_messages(self):
        with (patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),
              patch('entry.read_only',return_value=False),patch('entry.down',return_value=False),
              patch('entry.send') as physical,patch('entry.win32api.SetCursorPos') as move):
            win.GetForegroundWindow.return_value=9
            win.GetClientRect.return_value=(0,0,1920,1080)
            win.IsIconic.return_value=False
            args=((1,11),(640,510),(1080,1920),Mock(is_set=lambda:False,wait=lambda _:False),lambda h:True,True)
            self.assertTrue(entry.click(*args))
            self.assertEqual([c.args for c in win.PostMessage.call_args_list],
                             [(1,m,b,765<<16|960) for m,b in [(512,0),(513,1),(514,0)]])
            win.IsIconic.return_value=True
            self.assertFalse(entry.click(*args))
            win.IsIconic.return_value=False
            win.GetForegroundWindow.side_effect=[9,1]
            self.assertFalse(entry.click(*args))
            self.assertEqual(win.PostMessage.call_count,4)
            physical.assert_not_called()
            move.assert_not_called()

    def test_title_retry_scopes_app_state_to_verified_click(self):
        cue=Cue('enter',(640,509))
        with (patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),
              patch('entry.is_game',return_value=True),patch('entry.read_only',return_value=False),
              patch('entry.win32process.GetWindowThreadProcessId',return_value=(55,11)),
              patch('entry._attack_app_state',return_value=True) as state,
              patch('entry.click',return_value=True) as click):
            win.GetForegroundWindow.return_value=9
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1920,1080)
            stop=Mock(is_set=lambda:False,wait=lambda _:False)
            def retry(ok):
                return entry.retry_title((1,11),cue,entry.Viewport(1080,1920),stop,lambda:ok,cursor_sync=False)
            self.assertEqual(retry(False),'changed')
            state.assert_not_called()
            self.assertEqual(retry(True),'sent')
            click.assert_called_once()
            self.assertEqual([c.args[2] for c in state.call_args_list],[True,False])
            click.side_effect=OSError
            with self.assertRaises(OSError):retry(True)
            self.assertFalse(state.call_args.args[2])
            win.SetForegroundWindow.assert_not_called()

    def test_confirm_retry_scopes_app_state_to_verified_click(self):
        cue=Cue('confirm',(642,474))
        with (patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),
              patch('entry.is_game',return_value=True),patch('entry.read_only',return_value=False),
              patch('entry.win32process.GetWindowThreadProcessId',return_value=(55,11)),
              patch('entry._attack_app_state',return_value=True) as state,
              patch('entry.click',return_value=True) as click):
            win.GetForegroundWindow.return_value=9
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1920,1080)
            stop=Mock(is_set=lambda:False,wait=lambda _:False)
            def retry(ok):
                return entry.retry_confirm((1,11),cue,entry.Viewport(1080,1920),stop,lambda:ok,cursor_sync=False)
            self.assertEqual(retry(False),'changed')
            state.assert_not_called()
            self.assertEqual(retry(True),'sent')
            click.assert_called_once()
            self.assertEqual([c.args[2] for c in state.call_args_list],[True,False])
            click.side_effect=OSError
            with self.assertRaises(OSError):retry(True)
            self.assertFalse(state.call_args.args[2])
            win.SetForegroundWindow.assert_not_called()

    def test_confirm_retry_rejects_other_prompts(self):
        for cue in (Cue('enter',(642,474)),Cue('confirm',())):
            with patch('entry._retry_background') as retry:
                self.assertEqual(entry.retry_confirm((1,11),cue,entry.Viewport(1080,1920),Mock(),lambda:False),'changed')
            retry.assert_not_called()

    def test_monthly_retry_rechecks_then_restores_cursor(self):
        card=Cue('monthly',(640,566),'28')
        for case in ('ok','busy','focus','changed','stop','no_cursor','user_mouse','protected_move'):
            with self.subTest(case=case),ExitStack() as stack:
                def stub(name,**args):return stack.enter_context(patch('entry.'+name,**args))
                win=stub('w')
                stub('owner',side_effect=lambda h:(h,10+h))
                stub('win32process.GetWindowThreadProcessId',return_value=(55,11))
                state=stub('_attack_app_state',return_value=True)
                stub('is_game',side_effect=lambda h:h==1)
                stub('read_only',return_value=False)
                stub('down',return_value=False)
                stub('win32api.GetLastInputInfo',side_effect=[5,6] if case=='busy' else None,return_value=5)
                physical=stub('send')
                current=[9]
                old,target=(45,88),(960,849)
                mouse=[old]
                move=stub('win32api.SetCursorPos',side_effect=lambda p:mouse.__setitem__(0,p))
                win.GetCursorPos.side_effect=lambda:mouse[0]
                win.GetForegroundWindow.side_effect=lambda:current[0]
                win.GetClientRect.return_value=(0,0,1920,1080)
                win.IsIconic.return_value=False
                win.ClientToScreen.return_value=target
                stop=Mock(is_set=lambda:False,wait=lambda delay:case=='stop' and delay==.07)
                guard=stack.enter_context(patch('mouse_guard.protect'))
                guard.return_value.__enter__.return_value=lambda:True
                def refresh():
                    guard.assert_not_called()
                    self.assertEqual(current[0],9)
                    if case=='focus':current[0]=1
                    if case in ('user_mouse','protected_move'):mouse[0]=(800,400)
                    return case!='changed'
                result=entry.retry_monthly((1,11),card,entry.Viewport(1080,1920),stop,refresh,
                                           cursor_sync=case!='no_cursor',mouse_guard=case=='protected_move')
                self.assertEqual(result,{'ok':'sent','no_cursor':'sent','protected_move':'sent','busy':'busy'}.get(case,'changed'))
                self.assertEqual([c.args[2] for c in state.call_args_list],
                                 [True,False] if case in ('ok','no_cursor','protected_move','stop') else [])
                physical.assert_not_called()
                win.SetForegroundWindow.assert_not_called()
                buttons=[c.args[1] for c in win.PostMessage.call_args_list if c.args[1] in (513,514)]
                self.assertEqual(buttons,[513,514] if case in ('ok','no_cursor','protected_move') else [])
                if case=='ok':
                    self.assertEqual([c.args[0] for c in move.call_args_list],[target,old])
                if case=='no_cursor':move.assert_not_called()
                if case=='protected_move':guard.assert_called_once_with(1)
                self.assertEqual(mouse[0],(800,400) if case in ('user_mouse','protected_move') else old)

    def test_monthly_retry_checks_card_again_after_app_notification(self):
        for kind in entry.CARDS:
            for case in ('sent','changed','refused','stop','exception','other_pid'):
                with self.subTest(kind=kind,case=case),ExitStack() as stack:
                    def stub(name,**kw):return stack.enter_context(patch('entry.'+name,**kw))
                    win=stub('w')
                    win.IsIconic.return_value=False
                    win.GetClientRect.return_value=(0,0,1280,720)
                    win.GetForegroundWindow.return_value=9
                    stub('owner',return_value=(1,11))
                    stub('is_game',return_value=True)
                    stub('read_only',return_value=False)
                    stub('win32process.GetWindowThreadProcessId',return_value=(55,12 if case=='other_pid' else 11))
                    events=[]
                    def notify(h,target,on):
                        events.append('on' if on else 'off')
                        return case!='refused'
                    def verify():
                        events.append('verify')
                        return case!='changed' or 'on' not in events
                    def click(*a,**kwargs):
                        events.append('click')
                        if case=='exception':raise OSError('window lost')
                        return True
                    stub('_attack_app_state',side_effect=notify)
                    stub('click',side_effect=click)
                    stop=Mock(is_set=lambda:False,wait=lambda _:case=='stop')
                    def retry():
                        return entry.retry_monthly((1,11),Cue(kind,(640,564),'25'),entry.Viewport(720,1280),
                                                   stop,verify,cursor_sync=False)
                    if case=='exception':
                        with self.assertRaises(OSError):retry()
                    else:
                        self.assertEqual(retry(),'sent' if case=='sent' else 'changed')
                    expected=['verify','on','verify','click','off']
                    self.assertEqual(events,{'changed':['verify','on','verify','off'],'stop':['verify','on','off'],
                                             'refused':['verify','on'],'other_pid':['verify']}.get(case,expected))
                    win.SetForegroundWindow.assert_not_called()

    def test_monthly_retry_refuses_new_uid_and_keeps_receipt_pending(self):
        uid='1000000001'
        card=(10,Cue('monthly',(640,564),'25'))
        with patch('entry.monthly_ledger.needs_check',return_value=True),patch('entry.monthly_ledger.mark') as mark:
            # Two reads before the first click, two while rechecking the
            # persistent page, then a different UID on the fresh retry frame.
            result,events,_=self.replay([card]*14,background=True,uid=[uid]*4+['1000000002'])
            self.assertIn('UID 发生变化',result)
            self.assertEqual(events,[(10,(640,564))])
            mark.assert_not_called()

    def test_only_launcher_owned_config_error_can_be_dismissed_in_background(self):
        with (patch('entry.w') as win,patch('entry.owner',side_effect=lambda h:(h,10)),
              patch('entry.is_launcher',return_value=True),patch('entry.read_only',return_value=False),
              patch('entry.Capture') as capture,patch('entry.Vision') as vision,patch('entry.click') as click):
            win.GetForegroundWindow.return_value=9
            win.IsWindowEnabled.return_value=False
            win.GetWindow.side_effect=lambda h,k:2 if k==entry.wc.GW_ENABLEDPOPUP else 1 if h==2 else 0
            capture.return_value.grab.return_value=np.zeros((360,550,3),np.uint8)
            reader=vision.return_value
            call=lambda:entry.dismiss_config_error(1,'Launcher.exe',Mock(wait=lambda _:False),True)
            reader.words.return_value=SAVED
            self.assertFalse(call())
            click.assert_not_called()
            reader.words.return_value=[('获取配置异常',1,1),('请稍后重试或联系客服(-25)',2,2),('好的',275,300)]
            self.assertTrue(call())
            self.assertEqual(click.call_args.args[0],(2,10))
            self.assertTrue(click.call_args.args[-1])
            win.SetForegroundWindow.assert_not_called()
            click.reset_mock()
            with patch('entry.time.monotonic',side_effect=[10.,12.]):
                self.assertFalse(call())
            click.assert_not_called()

    def test_no_click_on_lost_focus(self):
        with patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),patch('entry.read_only',return_value=False), \
             patch('entry.send') as send,patch('entry.win32api.SetCursorPos') as move:
            win.GetForegroundWindow.return_value=9
            self.assertFalse(entry.click((1,11),(1100,580),(720,1280),Mock(is_set=lambda:False),lambda h:True))
            move.assert_not_called()
            send.assert_not_called()
