"""Offline Red Vine progress and accounting tests. No window input."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from test_vine_entry import canvas, paste
from vine import Vine, VinePlan, core, stage, gray, same_round_prompt, same_shop_next
from vine_vision import BANK, lifted, positions, informants


def screen(*labels):
    g=canvas()
    for key in labels:paste(g,BANK[key],*BANK['xy_'+key])
    return np.repeat(g[:,:,None],3,axis=2)


class Run(Vine):
    def __init__(self,*screens,**options):
        self.frames=list(screens)
        self.clicks=[]
        self.log=[]
        reader=Mock()
        reader.words.return_value=[]
        super().__init__(Mock(),self.log.append,VinePlan(**options),reader)

    def sample(self):
        return self.frames[0]

    def pause(self,t):
        pass

    def click(self,x,y,delay=.19):
        self.clicks.append((x,y))
        if len(self.frames)==1:raise AssertionError(('unexpected click',self.clicks))
        self.frames.pop(0)

    def wait(self,probe,reason,timeout=5,stable=2):
        a=self.sample()
        for _ in range(stable):
            result=probe(a,gray(a))
            if not result:raise core.BotError(reason)
        return result,a


class Takeover(TestCase):
    def setUp(self):
        self.loss=screen('loss','loss_info','loss_continue')
        self.lost_options=screen('loss','loss_again','loss_reward','chest')
        self.paid=screen('success','received','retry','leave')
        self.claim=screen('success','chest','claim','skip')

    def test_next_highlight_is_not_an_offer_change(self):
        before=gray(screen('shop','next'))
        before[34:51,242:252]=220
        before[195:310,306:370]=216
        after=before.copy()
        region=np.s_[628:664,757:847]
        after[region]=np.clip(before[region].astype(int)-18,0,255)
        self.assertGreater(np.abs(before[region].astype(int)-after[region]).mean(),14)
        self.assertTrue(same_shop_next(before,after))
        for y,b,x,r in [(34,51,242,252),(195,310,306,370),(635,655,771,840)]:
            changed=after.copy()
            changed[y:b,x:r]=0
            self.assertFalse(same_shop_next(before,changed))
        self.assertFalse(same_shop_next(before,gray(self.claim)))

    def test_continuation_tolerates_only_the_same_prompt(self):
        before=gray(screen('desk','blanks'))
        win=gray(screen('desk','blanks','round','prize'))
        self.assertTrue(same_round_prompt(before,win))
        self.assertFalse(same_round_prompt(win,before))
        self.assertFalse(same_round_prompt(before,gray(screen('round','prize'))))
        for after in (self.claim,self.loss,screen('shop','next')):
            self.assertFalse(same_round_prompt(before,gray(after)))

    def test_takeover_recovers_owned_crowns_in_screen_order(self):
        g=canvas()
        names=('heir','run_mult','pair_mult','two_pair_mult')
        for j,k in enumerate(names):paste(g,BANK[k],208,109+42*j)
        self.assertEqual(informants(g),names)

    def test_selected_requires_a_card_face(self):
        g=canvas()
        x=positions()[2]
        g[496:521,x:x+59]=186
        self.assertEqual(lifted(g),())
        g[496:521,x:x+59]=241
        self.assertEqual(lifted(g),(2,))

    def test_reject_ambiguous_reset(self):
        a=screen('table','wax','hand8','play')
        x=positions()[3]
        a[496:521,x:x+59]=245
        b=Run(a)
        with self.assertRaises(core.BotError):b.run()
        self.assertEqual(b.clicks,[])

    def test_advance_can_join_every_round_interrupt(self):
        for start,point in [
            (screen('desk','blanks'),(640,646)),
            (screen('round','prize'),(640,646)),
            (screen('begin','foe'),(640,646)),
            (screen('board','rules'),(639,647)),
            (screen('shop','next'),(802,646))
        ]:
            with self.subTest(stage=stage(gray(start))):
                b=Run(start,self.loss,advance=True,auto_enter=False,shop=False)
                b.run()
                self.assertEqual((b.started,b.spent,b.clicks),(1,0,[point]))

    def test_receipt_does_not_count_or_claim(self):
        for receipt in (self.paid,screen('success','retry','leave')):
            b=Run(receipt,screen('begin','foe'),self.loss)
            b.run()
            self.assertEqual((b.started,b.done,b.spent,b.clicks),(1,0,0,[(810,659),(640,646)]))

    def test_previous_loss_receipt_respects_retry(self):
        receipt=screen('loss','received','retry','leave')
        self.assertEqual(stage(gray(receipt)),'loss_receipt')
        b=Run(receipt,retry_loss=False)
        b.run()
        self.assertEqual((b.started,b.clicks),(0,[]))
        b=Run(receipt,screen('begin','foe'),self.loss,advance=True)
        b.run()
        self.assertEqual((b.started,b.spent,b.clicks),(1,0,[(810,660),(640,646)]))

    def test_receipt_checks_balance_before_budget_restart(self):
        for money in (None,4):
            b=Run(self.paid,claim=True,budget=5)
            with patch('vine.balance',return_value=money):
                if money is None:
                    with self.assertRaises(core.BotError):b.run()
                else:self.assertIn('不足',b.run())
            self.assertEqual((b.started,b.spent,b.clicks),(0,0,[]))

    def test_victory_stats_then_skip_once(self):
        stats=screen('success','win_info','loss_continue')
        self.assertEqual(stage(gray(stats)),'victory')
        b=Run(stats,self.claim,self.paid,self.loss,advance=True)
        b.run()
        self.assertEqual((b.started,b.done,b.spent),(1,1,0))
        self.assertEqual(b.clicks,[(640,666),(468,659),(467,659)])
        for key in ('claim','chest','skip','retry','leave'):
            self.assertNotEqual(stage(gray(screen('success','win_info','loss_continue',key))),'victory')
        self.assertFalse(stage(gray(screen('success','loss_continue'))))

    def test_unpaid_claim_uses_only_skip(self):
        b=Run(self.claim,self.paid,self.loss,advance=True)
        b.run()
        self.assertEqual((b.started,b.done,b.spent,b.clicks),(1,1,0,[(468,659),(467,659)]))

    def test_no_reentry_into_settlement_after_retry(self):
        b=Run(self.paid,self.claim)
        with self.assertRaises(core.BotError):b.run()
        self.assertEqual((b.spent,b.clicks),(0,[(810,659)]))

    def test_initial_skip_requires_background_and_unambiguous_prompt(self):
        words=[('是否放弃本局奖励',640,340),('确认',780,490)]
        dim=self.claim//2
        b=Run(dim,self.paid,self.loss)
        b.v.words.return_value=words
        b.run()
        self.assertEqual((b.spent,b.clicks),(0,[(780,490),(467,659)]))
        for a,txt,paid in [(screen(),words,False),(dim,words,True),
                           (dim,[('是否消耗体力放弃奖励',600,300),words[1]],False)]:
            b=Run(a,claim=paid,budget=5 if paid else 0)
            b.v.words.return_value=txt
            with self.assertRaises(core.BotError):b.run()
            self.assertEqual(b.clicks,[])

    def test_generic_reward_does_not_authorize_dismissal(self):
        for keys in [('roam_got','roam_close'),('item_label','item_back'),
                     ('roam_back','roam_label'),('roam_title','roam_back')]:
            b=Run(screen(*keys))
            with self.assertRaises(core.BotError):b.run()
            self.assertFalse(b.clicks)

    def test_advice_never_dismisses_overlays(self):
        for a in (screen('stamp_back','rose_text','hand8'),screen('board','rules'),
                  screen('table','hand8','rules_icon','sell'),self.loss,self.paid,self.claim):
            b=Run(a,advice=True)
            self.assertIn('请',b.run())
            self.assertEqual((b.started,b.spent,b.clicks),(0,0,[]))

    def test_advance_from_settled_uses_selection_instead_of_retry(self):
        first=screen('hero','role_heading','role_next','challenge','role_2','role_3','role_4')
        b=Run(self.paid,first,advance=True)
        with patch('vine.start_next',return_value=False) as advance:
            self.assertIn('没有后续',b.run())
        self.assertEqual(advance.call_args.args[1],'hero')
        self.assertEqual((b.started,b.clicks),(0,[(467,659)]))

    def test_failed_round_uses_one_attempt(self):
        b=Run(self.lost_options,screen('begin','foe'),self.loss,rounds=2,advance=True)
        b.run()
        self.assertEqual((b.started,b.spent,b.clicks),(2,0,[(649,660),(640,646)]))

    def test_finishing_animation_yields_to_result_without_input(self):
        a=screen('table','wax','hand8','empty')
        b=Run(self.loss)
        with patch('vine.read_hand',return_value=tuple('ABCDEFGH')),patch('vine.counters',return_value=None):
            b.play(a)
        self.assertEqual(b.clicks,[])

    def test_changed_selection_cannot_submit(self):
        a=screen('table','wax','hand8','play')
        x=positions()[2]
        a[496:521,x:x+59]=245
        b=Run(a,a)
        with patch('vine.read_hand',return_value=tuple('ABCDEFGH')):
            with self.assertRaises(core.BotError):b.run()
        self.assertEqual(b.clicks,[(x+36,557)])
