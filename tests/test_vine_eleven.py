"""Offline eleven-card hand regressions (尔阁 特权 after purchase).

The 11-card row is normalized from 1920x1080 centres
569,649,...,1370 / y=899.  At 1280x720 the old detector saw the table sort
marker and assumed ten slots, so the hand read failed and lifted slots
7..11 were partly missed.  These tests use only synthetic frames and the
packaged templates; no window, capture or input is used.
"""
from unittest import TestCase

from tests.test_ui_guard import CARDS, cards_frame
from tests.test_vine_takeover import TimedRun, screen
from vine import delayed_click_check, gray
from vine_vision import (RAISED_RANKS, RANK_TEMPLATES, hand_layout,
                         hand_size, hand_spacing, lifted, positions, read_hand)


CARDS11=('KR','JR','JB','TR','TB','9R','9B','7Y','7G','4R','3B')
CENTERS=tuple(round(v/1.5) for v in
              (569,649,729,809,889,969,1050,1130,1210,1290,1370))
COLORS={'Y':(0,140,200),'R':(0,0,190),'G':(100,170,25),'B':(190,80,30)}


def rank_template(name):
    return next(t for key,t in RANK_TEMPLATES if key==name)


def raised_template(name):
    return next(t[1] for key,t in RAISED_RANKS if key==name)


def frame11(picked=(),*,dx=0,dy=0,top_gap=False):
    """Synthetic 11-card table with real rank/suit pixels.

    Selected cards move up: their raised rank sits above the normal rank band
    and the bottom probe area becomes dark, matching the real before/after
    frames.  ``top_gap`` removes the bright top strip to exercise the lower
    dark-gap candidate probe while keeping the raised-rank proof.
    """
    picked=set(picked)
    frame=screen('table','wax','play' if picked else 'empty')
    for j,left in enumerate(positions(11)):
        x=left+dx
        rank,suit=CARDS11[j]
        color=COLORS[suit]
        if j in picked:
            frame[496+dy:620+dy,x:x+52]=232
            frame[541+dy:586+dy,x+19:x+50]=color
            t=raised_template(rank)
            frame[482+dy:482+dy+t.shape[0],x-28:x-28+t.shape[1]]=t[:,:,None]
            if top_gap:
                frame[507+dy:521+dy,x:x+52]=45
        else:
            frame[537+dy:650+dy,x:x+52]=244
            t=rank_template(rank)
            frame[541+dy:541+dy+t.shape[0],x+2:x+2+t.shape[1]]=t[:,:,None]
            frame[572+dy:617+dy,x+19:x+50]=color
    return frame


class ElevenGeometry(TestCase):
    def test_native_centers_match_click_points(self):
        self.assertEqual(len(positions(11)),11)
        self.assertEqual(tuple(x+26 for x in positions(11)),CENTERS)
        layout=hand_layout(gray(frame11()))
        self.assertEqual(len(layout.xs),11)
        self.assertFalse(layout.shifted)
        for j in range(11):
            self.assertEqual(layout.point(j),(CENTERS[j],588))
            self.assertEqual(layout.point(j,True),(CENTERS[j],557))

    def test_eleven_layout_matches_small_calibrated_shift(self):
        first=hand_layout(gray(frame11(dx=-2)),11)
        second=hand_layout(gray(frame11(dx=-2,picked=(6,))),11)
        self.assertEqual(first.xs,tuple(x-2 for x in positions(11)))
        self.assertTrue(first.matches(second))


class ElevenRecognition(TestCase):
    def test_reads_all_eleven_faces_and_spacing(self):
        frame=frame11()
        g=gray(frame)
        self.assertEqual(hand_size(g),11)
        self.assertEqual(read_hand(frame),CARDS11)
        evidence=hand_spacing(g)
        self.assertEqual((evidence.state,evidence.count),('aligned',11))

    def test_eight_and_ten_hands_are_never_promoted_to_eleven(self):
        for n in (8,10):
            with self.subTest(n=n):
                frame=cards_frame(n)
                self.assertEqual(hand_size(gray(frame)),n)
                self.assertEqual(len(hand_layout(gray(frame)).xs),n)
                self.assertEqual(read_hand(frame),CARDS[:n])
        selected=cards_frame(10,picked=(5,6,7,8,9))
        self.assertEqual(hand_size(gray(selected)),10)

    def test_weak_rank_evidence_does_not_force_eleven(self):
        frame=frame11()
        for j in range(5,11):
            x=positions(11)[j]
            frame[541:562,x+2:x+24]=244
        self.assertEqual(hand_size(gray(frame)),10)
        self.assertFalse(read_hand(frame))

    def test_switching_between_eleven_and_ten_uses_current_evidence(self):
        eleven,ten=frame11(),cards_frame(10)
        self.assertEqual(hand_size(gray(eleven)),11)
        self.assertEqual(len(hand_layout(gray(eleven)).xs),11)
        self.assertEqual(hand_size(gray(ten)),10)
        self.assertEqual(len(hand_layout(gray(ten)).xs),10)
        self.assertEqual(hand_size(gray(eleven)),11)
        self.assertEqual(read_hand(eleven),CARDS11)


class ElevenLift(TestCase):
    def test_rightmost_five_raised_are_verified_and_read(self):
        picked=(6,7,8,9,10)
        for top_gap in (False,True):
            with self.subTest(top_gap=top_gap):
                frame=frame11(picked=picked,top_gap=top_gap)
                g=gray(frame)
                self.assertEqual(hand_size(g),11)
                self.assertEqual(lifted(g),picked)
                self.assertEqual(read_hand(frame,allow_selected=True),CARDS11)

    def test_bright_top_and_dark_foot_without_raised_rank_is_not_lifted(self):
        frame=frame11()
        for j in (3,7,10):
            x=positions(11)[j]
            frame[496:521,x:x+52]=240
            frame[636:642,x+21:x+37]=45
        self.assertEqual(hand_size(gray(frame)),11)
        self.assertEqual(lifted(gray(frame)),())


class ElevenSelection(TestCase):
    def test_select_and_unselect_rightmost_card_clicks_its_slot(self):
        before=frame11()
        after=frame11(picked=(10,))
        bot=TimedRun(before,after)
        bot.set_selection(CARDS11,(),(10,))
        self.assertEqual(bot.clicks,[(CENTERS[10],588)])
        bot=TimedRun(after,before)
        bot.set_selection(CARDS11,(10,),())
        self.assertEqual(bot.clicks,[(CENTERS[10],557)])

    def test_delayed_click_recognizes_eleven_slot_positions(self):
        frame=frame11()
        layout=hand_layout(gray(frame))
        pixel=tuple(2*v for v in layout.point(5))
        self.assertEqual(delayed_click_check(frame,frame,pixel),('',False))
        bad=tuple(2*v for v in (layout.point(5)[0]+90,layout.point(5)[1]))
        reason,retry=delayed_click_check(frame,frame,bad)
        self.assertTrue(reason)
