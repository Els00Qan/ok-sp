"""QA84 hotel shop: narrow recheck after a delivered right table sidestep."""
import unittest
from unittest.mock import patch

import numpy as np

from hotel_motion import Feedback
from hotel_route import Route, TABLE_STEP_WINDOW


_MISSING=object()

# The five offline-reviewed shop frames from evidence.json.
EVIDENCE_CASES=(
    ('group-1-inside-shop-hard-4-12',
     dict(kind='hard',floor=4,hint=(482,200),inside=True,walks=2,
          original=(600,201),stamp=18.843),('hard',479,200)),
    ('group-2-retake-hard-4-12',
     dict(kind='hard',floor=4,hint=(478,218),inside=False,walks=3,
          original=(600,220),stamp=73.281),('hard',478,218)),
    ('group-3-inside-shop-normal-10-12',
     dict(kind='normal',floor=10,hint=(482,201),inside=True,walks=2,
          original=(600,201),stamp=50.157),('normal',479,200)),
    ('group-4-retake-normal-10-12-drift-left-5',
     dict(kind='normal',floor=10,hint=(483,218),inside=False,walks=3,
          original=(600,219),stamp=96.219),('normal',478,218)),
    ('group-5-retake-normal-10-12-drift-left-3',
     dict(kind='normal',floor=10,hint=(480,218),inside=False,walks=3,
          original=(600,219),stamp=152.016),('normal',477,218)),
)


class HotelShopRecheck(unittest.TestCase):
    def setUp(self):
        self.frame=np.zeros((720,1280,3),np.uint8)
        self.gray=self.frame[:,:,0]

    def route(self,*,kind='hard',floor=4,hint=(482,200),inside=False,walks=2,
              original=(600,201),stamp=18.843,now=None,door_id=1,step_door=None,
              room=None,step_room=None,step_kind=None,background=True,vendor=False,
              recover_at=0.,pending=None,last=None,table=True):
        r=Route()
        room=room if room is not None else (floor,12)
        r.floor,r.total=floor,room[1]
        r.confirmed_room=room
        r.background=background
        r.door_id=door_id
        r.walks=walks
        r.pending=pending if pending is not None else kind
        r.door_hint=(kind,hint[0],hint[1])
        r.last=last if last is not None else (r.pending,'walk',(hint[0],hint[1]))
        r.inside_shop=inside
        r.vendor=vendor
        r.recover_at=recover_at
        r.now=(stamp+1.) if now is None else now
        if table:
            r.table_step=(step_room if step_room is not None else room,
                          door_id if step_door is None else step_door,
                          'sidestep_table_'+(kind if step_kind is None else step_kind),
                          original,stamp)
        return r

    def run_confirm(self,route,fresh,*,floor_value=_MISSING,doorway_value=_MISSING,
                    combat_value=_MISSING,timed='',reader=_MISSING):
        calls={'floor_number':0,'doorway':0,'combat_target':0}
        def floor_number(*args,**kwargs):
            calls['floor_number']+=1
            return route.confirmed_room if floor_value is _MISSING else floor_value
        def doorway(*args,**kwargs):
            calls['doorway']+=1
            return fresh if doorway_value is _MISSING else doorway_value
        def combat_target(target,*args,**kwargs):
            calls['combat_target']+=1
            return target if combat_value is _MISSING else combat_value
        with patch('hotel_route.floor_number',side_effect=floor_number), \
                patch('hotel_route.doorway',side_effect=doorway), \
                patch('hotel_route.combat_target',side_effect=combat_target), \
                patch('hotel.timed_battle',return_value=timed):
            ok=route.confirm_walk(self.frame,self.gray,
                                  object() if reader is _MISSING else reader)
        return ok,calls

    def test_all_five_evidence_rechecks_pass_with_real_validations(self):
        for name,kwargs,fresh in EVIDENCE_CASES:
            with self.subTest(name=name):
                route=self.route(**kwargs)
                before=route.table_step
                ok,calls=self.run_confirm(route,fresh)
                self.assertTrue(ok)
                self.assertEqual(calls,{'floor_number':1,'doorway':1,'combat_target':1})
                self.assertEqual(route.table_step,before)

    def test_same_door_at_same_position_passes_without_table_exception(self):
        route=self.route(kind='normal',floor=10,hint=(482,201),inside=False,
                         walks=2,original=(600,201),stamp=50.157,table=False)
        ok,calls=self.run_confirm(route,('normal',482,201))
        self.assertTrue(ok)
        self.assertEqual(calls,{'floor_number':1,'doorway':1,'combat_target':1})

    def test_table_step_evidence_limits_are_shared_and_narrow(self):
        base=dict(kind='normal',floor=10,hint=(482,201),inside=True,walks=2,
                  original=(600,201),stamp=50.157)
        ok=lambda r,kind='normal',x=479,y=200: r.table_step_evidence(kind,x,y,r.floor,r.now)
        self.assertTrue(ok(self.route(**base)))
        variants=(
            ('background',dict(base,background=False)),
            ('vendor',dict(base,vendor=True)),
            ('recover_at',dict(base,recover_at=12.)),
            ('room-2-12',dict(base,floor=2,room=(2,12))),
            ('room-9-12',dict(base,floor=9,room=(9,12))),
            ('room-11-12',dict(base,floor=11,room=(11,12))),
            ('floor-room-mismatch',dict(base,floor=10,room=(4,12))),
            ('step-room-mismatch',dict(base,step_room=(4,12))),
            ('door-id-mismatch',dict(base,step_door=2)),
            ('invalid-door-id',dict(base,door_id=0,step_door=0)),
            ('kind-mismatch',dict(base,step_kind='hard')),
            ('kind-final',dict(base,kind='final')),
            ('kind-supply',dict(base,kind='supply')),
            ('no-table-step',dict(base,table=False)),
            ('original-too-close',dict(base,original=(540,201))),
            ('original-too-far',dict(base,original=(650,201))),
            ('original-y-drift',dict(base,original=(600,212))),
        )
        for name,kwargs in variants:
            with self.subTest(name=name):
                r=self.route(**kwargs)
                self.assertFalse(ok(r,kind=kwargs.get('kind','normal')))
        r=self.route(**base)
        self.assertFalse(ok(r,x=464,y=201))
        self.assertFalse(ok(r,x=511,y=201))
        self.assertFalse(ok(r,x=479,y=184))
        self.assertFalse(ok(r,x=479,y=231))

    def test_table_step_window_is_strictly_bounded(self):
        base=dict(kind='normal',floor=10,hint=(482,201),inside=True,walks=2,
                  original=(600,201),stamp=50.157)
        fresh=('normal',479,200)
        for delta,expected in ((0.,False),(-.01,False),(.01,True),
                               (TABLE_STEP_WINDOW,True),(TABLE_STEP_WINDOW+.01,False)):
            with self.subTest(delta=delta):
                route=self.route(**base,now=50.157+delta)
                self.assertEqual(self.run_confirm(route,fresh)[0],expected)

    def test_confirm_walk_negative_constraints_still_reject(self):
        base=dict(kind='normal',floor=10,hint=(482,201),inside=False,walks=2,
                  original=(600,201),stamp=50.157)
        fresh=('normal',479,200)
        ok,_=self.run_confirm(self.route(**base),fresh)
        self.assertTrue(ok)
        variants=(
            ('background',dict(base,background=False)),
            ('vendor',dict(base,vendor=True)),
            ('recover_at',dict(base,recover_at=10.5)),
            ('no-table-step-inside',dict(base,inside=True,table=False)),
            ('room-2-12-inside',dict(base,floor=2,room=(2,12),inside=True)),
            ('room-9-12-inside',dict(base,floor=9,room=(9,12),inside=True)),
            ('room-11-12-inside',dict(base,floor=11,room=(11,12),inside=True)),
            ('door-id-inside',dict(base,inside=True,door_id=2,step_door=1)),
            ('step-door-mismatch-inside',dict(base,inside=True,step_door=2)),
            ('step-room-mismatch-inside',dict(base,inside=True,step_room=(4,12))),
            ('kind-mismatch-inside',dict(base,inside=True,step_kind='hard')),
            ('original-too-close-inside',dict(base,inside=True,original=(540,201))),
            ('original-too-far-inside',dict(base,inside=True,original=(650,201))),
            ('original-y-drift-inside',dict(base,inside=True,original=(600,212))),
        )
        for name,kwargs in variants:
            with self.subTest(name=name):
                route=self.route(**kwargs)
                ok,_=self.run_confirm(route,fresh)
                self.assertFalse(ok)

    def test_walkable_range_and_close_crest_stay_required(self):
        # inside_shop=True keeps this strictly on the new narrow exception.
        base=dict(kind='normal',floor=10,hint=(505,201),inside=True,walks=2,
                  original=(600,201),stamp=50.157)
        for fresh in (('normal',512,201),('normal',464,201)):
            with self.subTest(fresh=fresh):
                route=self.route(**dict(base,hint=(505,201) if fresh[1]>480 else (470,201)))
                self.assertFalse(self.run_confirm(route,fresh)[0])
        route=self.route(**dict(base,hint=(482,220),original=(600,220)))
        self.assertFalse(self.run_confirm(route,('normal',479,235))[0])
        route=self.route(**dict(base,hint=(482,190),original=(600,190)))
        self.assertFalse(self.run_confirm(route,('normal',479,182))[0])
        # Before/after crest coordinates must stay close even when table_step is valid.
        for fresh in (('normal',492,218),('normal',499,218),('normal',500,218)):
            with self.subTest(fresh=fresh):
                route=self.route(kind='normal',floor=10,hint=(483,218),inside=False,walks=3,
                                 original=(600,219),stamp=96.219)
                self.assertFalse(self.run_confirm(route,fresh)[0])
        # The narrow exception accepts at most 8 px x and 6 px y drift from
        # the checked hint; wider shifts must not ride on the 104 px tolerance.
        for fresh,expected in ((('normal',491,218),True),(('normal',492,218),False)):
            with self.subTest(fresh=fresh):
                route=self.route(kind='normal',floor=10,hint=(483,218),inside=True,walks=3,
                                 original=(600,219),stamp=50.157)
                self.assertEqual(self.run_confirm(route,fresh)[0],expected)
        for y,expected in ((207,True),(208,False)):
            with self.subTest(y=y):
                route=self.route(kind='normal',floor=10,hint=(482,201),inside=True,walks=2,
                                 original=(600,201),stamp=50.157)
                self.assertEqual(self.run_confirm(route,('normal',479,y))[0],expected)
        route=self.route(kind='normal',floor=10,hint=(482,201),inside=True,walks=2,
                         original=(600,201),stamp=50.157)
        self.assertFalse(self.run_confirm(route,('normal',498,201))[0])
        route=self.route(kind='normal',floor=10,hint=(483,190),inside=False,walks=3,
                         original=(600,190),stamp=96.219)
        self.assertFalse(self.run_confirm(route,('normal',480,184))[0])
        # Without a recorded table step, the original wider lateral check stays.
        plain=dict(kind='normal',floor=10,hint=(482,201),inside=False,walks=2,
                   original=(600,201),stamp=50.157,table=False)
        self.assertTrue(self.run_confirm(self.route(**plain),('normal',498,201))[0])
        self.assertFalse(self.run_confirm(self.route(**plain),('normal',499,201))[0])

    def test_battle_clock_vetoes_narrow_recheck(self):
        for inside in (True,False):
            with self.subTest(inside=inside):
                route=self.route(kind='normal',floor=10,hint=(482,201),inside=inside,
                                 walks=2,original=(600,201),stamp=50.157)
                ok,_=self.run_confirm(route,('normal',479,200),timed='fight')
                self.assertFalse(ok)

    def test_floor_doorway_and_combat_target_are_not_bypassed(self):
        base=dict(kind='normal',floor=10,hint=(482,201),inside=True,walks=2,
                  original=(600,201),stamp=50.157)
        fresh=('normal',479,200)
        route=self.route(**base)
        ok,calls=self.run_confirm(route,fresh,floor_value=(11,12))
        self.assertFalse(ok)
        self.assertEqual(calls,{'floor_number':1,'doorway':0,'combat_target':0})
        route=self.route(**base)
        ok,calls=self.run_confirm(route,fresh,doorway_value=None)
        self.assertFalse(ok)
        self.assertEqual(calls,{'floor_number':1,'doorway':1,'combat_target':0})
        route=self.route(**base)
        ok,calls=self.run_confirm(route,fresh,doorway_value=('hard',479,200))
        self.assertFalse(ok)
        self.assertEqual(calls,{'floor_number':1,'doorway':1,'combat_target':0})
        route=self.route(**base)
        ok,calls=self.run_confirm(route,fresh,combat_value=('normal',480,200))
        self.assertFalse(ok)
        self.assertEqual(calls,{'floor_number':1,'doorway':1,'combat_target':1})
        route=self.route(**base)
        ok,calls=self.run_confirm(route,fresh,combat_value=None)
        self.assertFalse(ok)
        self.assertEqual(calls,{'floor_number':1,'doorway':1,'combat_target':1})

    def test_only_normal_and_hard_doors_reuse_table_step(self):
        for kind in ('final','supply'):
            with self.subTest(kind=kind):
                route=self.route(kind=kind,floor=10,hint=(482,201),inside=True,
                                 walks=2,original=(600,201),stamp=50.157)
                ok,calls=self.run_confirm(route,(kind,479,200))
                self.assertFalse(ok)
                self.assertEqual(calls['doorway'],0)

    def test_existing_confirm_walk_guards_still_apply(self):
        base=dict(kind='normal',floor=10,hint=(482,201),inside=False,walks=2,
                  original=(600,201),stamp=50.157)
        fresh=('normal',479,200)
        route=self.route(**base)
        route.last=('normal','walk',(482,200))
        self.assertFalse(self.run_confirm(route,fresh)[0])
        route=self.route(**base)
        route.pending='hard'
        self.assertFalse(self.run_confirm(route,fresh)[0])
        route=self.route(**base)
        self.assertFalse(self.run_confirm(route,fresh,reader=None)[0])

    def test_door_approach_and_confirm_walk_share_table_step_gate(self):
        def decide(inside=True,door_id=1):
            route=self.route(kind='normal',floor=10,hint=(482,201),inside=True,
                             walks=2,original=(600,201),stamp=10.)
            route.focus_kind='normal'
            route.pending='sidestep_table_normal'
            route.last=(route.pending,'right',(600,201))
            route.record('right',10.)
            route.inside_shop=inside
            route.door_id=door_id
            route.stale_turns=2
            for t in (10.7,11.1):
                route.now=t
                seen=route._door_approach(None,None,t,None,10,('normal',479,200),None,Feedback())
                if t==10.7:self.assertFalse(seen.action)
            return seen.action
        self.assertEqual(decide(),'walk')
        self.assertNotEqual(decide(inside=False),'walk')
        self.assertNotEqual(decide(door_id=2),'walk')
        self.assertNotEqual(decide(door_id=0),'walk')
        route=self.route(kind='normal',floor=10,hint=(482,201),inside=True,
                         walks=2,original=(600,201),stamp=10.,door_id=0,table=False)
        route.pending='sidestep_table_normal'
        route.last=(route.pending,'right',(600,201))
        route.record('right',10.)
        self.assertIsNone(route.table_step)


if __name__=='__main__':
    unittest.main()
