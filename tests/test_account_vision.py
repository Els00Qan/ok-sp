"""Synthetic panels and OCR tokens only. Do not retain account screenshots."""
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from account_vision import LoginView, UIDConflict, detect, read_uid


def read(panel,words):
    reader = Mock()
    reader.words.return_value = words
    return detect(panel,reader)


def login(expanded=False):
    img = np.full((675,900,3),21,np.uint8)
    img[226:310,58:842] = 27
    tip,ends = (259,276) if expanded else (276,259)
    for x in (774,808):
        cv2.line(img,(791,tip),(x,ends),(120,205,225),4)
    img[485:565,265:640] = 230
    words = [('登录其他账号',450,605),('一键登录',450,523),('123****4567',226,266)]
    if expanded:
        img[326:570,58:842] = 27
        img[340:516,823:827] = 186
        for y,text in ((383,'123****4567'),(476,'134****5678'),(569,'145****6789')):
            cv2.circle(img,(106,y),18,(255,255,255),-1)
            words.append((text,226,y-15))
    return img,words


def logout(keep=True,remove=False):
    img = np.full((770,900,3),21,np.uint8)
    img[203:333,51:849] = img[389:569,51:849] = 27
    img[638:710,490:780] = 225
    for y,on in ((279,remove),(494,keep)):
        cv2.circle(img,(86,y),16,(235,)*3 if on else (70,)*3,2)
        if on:
            cv2.circle(img,(86,y),7,(250,)*3,-1)
    words = [('退出登录',440,66),('退出并清除登录记录',272,250),
             ('退出并保留登录记录',272,444),('取消',248,674),('退出',640,674)]
    return img,words


class AccountVisionTests(TestCase):
    def test_exit_requires_keep_selected_and_clear_unselected(self):
        self.assertEqual(read(*logout()),LoginView('logout_ready',(640,674)))
        self.assertEqual(read(*logout(False,True)),LoginView('logout_unselected',(86,494)))
        for state in (True,False):
            self.assertEqual(read(*logout(state,state)),LoginView())

    def test_missing_keep_text_or_covered_radio_cannot_exit(self):
        img,words = logout()
        self.assertEqual(read(img,words[:2]+words[3:]),LoginView())
        img[470:516,62:110] = 26
        self.assertEqual(read(img,words),LoginView())

    def test_coordinates_follow_the_field_in_resized_game(self):
        img,words = login()
        frame = np.zeros((720,1280,3),np.uint8)
        frame[200:538,405:855] = cv2.resize(img,(450,338))
        view = read(frame,words)
        self.assertEqual(view.kind,'login')
        self.assertEqual(view.account,'123****4567')
        self.assertEqual(view.point,(630,462))
        self.assertEqual(view.expand,(800,334))

    def test_list_ignores_clipped_number_and_never_offers_login(self):
        img,words = login(True)
        view = read(img,words)
        self.assertEqual(view.kind,'list')
        self.assertIsNone(view.point)
        self.assertEqual(view.rows,(('123****4567',(226,383)),('134****5678',(226,476))))
        self.assertFalse(view.at_bottom)
        self.assertFalse(view.incomplete)
        img[340:382,823:827] = 27
        img[516:558,823:827] = 186
        self.assertTrue(read(img,words).at_bottom)

    def test_missing_ocr_row_is_incomplete(self):
        img,words = login(True)
        view = read(img,words[:-2])
        self.assertTrue(view.incomplete)
        self.assertEqual(len(view.rows),1)

    def test_never_returns_unmasked_or_ambiguous_numbers(self):
        img,words = login()
        self.assertEqual(read(img,words[:-1]+[('12345678901',226,266)]),LoginView())
        self.assertEqual(read(img,words+[('156****9999',226,266)]),LoginView())

    def test_verification_blocks_even_with_underlying_login(self):
        img,words = login()
        for text in ('请输入验证码','密码登录','请拖动滑块'):
            self.assertEqual(read(img,words+[(text,450,330)]),LoginView('blocked'))
        img[:] = 0
        self.assertEqual(read(img,words),LoginView())
        self.assertEqual(read(img,[('安全验证',100,100)]),LoginView('blocked'))


class NativeUIDTests(TestCase):
    # Only synthetic pixels and invented identifiers. Do not initialize OCR.
    uid='0'*10
    other='9'*10

    @staticmethod
    def sample():
        from vision import Vision
        reader=Vision.__new__(Vision)
        task=np.zeros((720,1280,3),np.uint8)
        hud=np.zeros((1440,2560,3),np.uint8)
        hud[1372:,16:286]=(17,41,93)
        reader.remember_uid_frame(task,hud)
        return reader,task,hud

    @staticmethod
    def native(uid,y=40):
        return [(uid,162,y),('Uid：',42,y)]

    def test_same_frame_uses_native_bgr_copy_and_two_scales_only_after_empty_reads(self):
        reader,task,hud=self.sample()
        hud.fill(0)
        reader.words=Mock(side_effect=[[],[],self.native(self.uid,24),self.native(self.uid,58)])
        self.assertEqual(read_uid(task,reader),self.uid)
        calls=reader.words.call_args_list
        self.assertEqual([c.args[-1] for c in calls],[3,4,2,3])
        for idx,c in enumerate(calls):
            img,*box,threshold,scale=c.args
            self.assertEqual(threshold,.82)
            if idx<2:
                self.assertIs(img,task)
                self.assertEqual(box,[8,686,143,720])
            else:
                self.assertEqual(img.shape,(68,270,3))
                self.assertEqual(box,[0,0,270,68])
                self.assertTrue((img==(17,41,93)).all())
                self.assertFalse(np.shares_memory(hud,img))

    def test_normalized_account_change_never_retries_on_the_native_crop(self):
        from training_goal_scan import _same_account
        reader,task,_=self.sample()
        for blanks in (0,1):
            reader.words=Mock(side_effect=[[]]*blanks+[[('UID:'+self.other,67,702)]])
            self.assertIs(_same_account(task,reader,self.uid),False)
            self.assertEqual(reader.words.call_count,blanks+1)

    def test_conflicting_native_numbers_cannot_fall_through_to_tighter_crops(self):
        from training_goal_scan import _same_account
        from resilience import recoverable
        reader,task,_=self.sample()
        for a,b in ((self.uid,self.other),(self.other,self.uid)):
            reader.words=Mock(side_effect=[[],[],self.native(a),self.native(b)])
            with self.assertRaises(UIDConflict) as ex:
                _same_account(task,reader,self.uid)
            self.assertFalse(recoverable(ex.exception))
            self.assertNotIn(a,str(ex.exception))
            self.assertNotIn(b,str(ex.exception))
            self.assertEqual(reader.words.call_count,4)

    def test_native_read_rejects_missing_partial_unlabeled_or_out_of_band_text(self):
        reader,task,_=self.sample()
        good=self.native(self.uid)
        for bad in ([],[(self.uid,110,42)],self.native(self.uid[:-1]),self.native(self.uid+'1'),
                    self.native(self.uid,23),self.native(self.uid,59),[('UID:O'+self.uid[1:],110,42)]):
            for a,b in ((good,bad),(bad,good),(bad,bad)):
                reader.words=Mock(side_effect=[[],[],a,b])
                self.assertEqual(read_uid(task,reader),'')

    def test_explicit_length_is_preserved_for_nonstandard_profiles(self):
        reader,task,_=self.sample()
        for digits,width in ((8,270),(11,294),(12,318)):
            number='0'*digits
            reader.words=Mock(side_effect=[[],[],self.native(number),self.native(number)])
            self.assertEqual(read_uid(task,reader,digits=digits),number)
            self.assertEqual(reader.words.call_args.args[0].shape,(68,width,3))

    def test_does_not_reuse_same_sized_copy_previous_frame_or_unrelated_reader(self):
        reader,task,hud=self.sample()
        replacement=task.copy()
        proxy=Mock(_uid_frame=reader._uid_frame)
        for candidate,frame in ((reader,replacement),(Mock(),task),(proxy,task)):
            candidate.words=Mock(side_effect=[[],[]])
            self.assertFalse(read_uid(frame,candidate))
            self.assertEqual(candidate.words.call_count,2)
        reader.remember_uid_frame(replacement,hud)
        reader.words=Mock(side_effect=[[],[]])
        self.assertFalse(read_uid(task,reader))
        for unsupported in (replacement,hud[:,:,:2],hud[:1000],None):
            reader.remember_uid_frame(replacement,hud)
            reader.remember_uid_frame(replacement,unsupported)
            reader.words=Mock(side_effect=[[],[]])
            self.assertFalse(read_uid(replacement,reader))

    def test_running_read_cannot_return_after_the_reader_changes_frame(self):
        reader,task,hud=self.sample()
        replacement=task.copy()
        def words(img,x,y,r,b,threshold,scale):
            if img is task:return []
            if scale==3:reader.remember_uid_frame(replacement,hud)
            return self.native(self.uid)
        reader.words=words
        self.assertFalse(read_uid(task,reader))

    def test_source_and_task_are_not_retained_and_expired_crop_is_released(self):
        import gc
        import weakref
        reader,task,hud=self.sample()
        backing=weakref.ref(hud)
        task_ref=weakref.ref(task)
        crop=weakref.ref(reader._uid_frame.region)
        del hud
        gc.collect()
        self.assertIsNone(backing())
        self.assertIsNotNone(crop())
        del task
        gc.collect()
        self.assertIsNone(task_ref())
        self.assertIsNone(crop())
        self.assertIsNone(reader._uid_frame)
