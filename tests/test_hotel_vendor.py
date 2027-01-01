"""QA85 offline unit tests for the pure clerk-search planner."""
import unittest

from hotel_vendor import (
    Decision, Marker, VendorSearch, SHOP_NAME, SHOP_ROOMS,
    MAX_SIDE_STEPS, MIN_PROGRESS, AIM_X, AIM_TOLERANCE, MARKER_WINDOW,
)


def marker(x=303, y=194, name=SHOP_NAME):
    return Marker(x, y, name)


def base(**overrides):
    values = dict(
        background=True, enabled=True,
        room=(10, 12), confirmed_room=(10, 12), live_room=(10, 12),
        stage_doors=True, vendor=False, marker=None,
        vendor_prompt=False, battle=False, menu=False, left_shop=False,
    )
    values.update(overrides)
    return values


class VendorSearchUnit(unittest.TestCase):
    def assert_only_lateral(self, decision):
        self.assertIn(decision.kind, ("idle", "wait", "side", "retreat", "handoff", "done"))
        self.assertIn(decision.move, ("", "left", "right"))
        self.assertNotIn("F", decision.name)
        self.assertFalse(decision.name.endswith("_F"))

    def test_marker_needs_two_fresh_frames_before_any_proposal(self):
        search = VendorSearch()
        first = search.update(0., **base(marker=marker()))
        self.assert_only_lateral(first)
        self.assertEqual(first.kind, "wait")
        self.assertIsNone(search.attempted_room)
        self.assertFalse(search.active)
        self.assertFalse(search.recorded_side("left", 0.))

        second = search.update(.2, **base(marker=marker()))
        self.assert_only_lateral(second)
        self.assertEqual(second.kind, "side")
        self.assertEqual(second.move, "left")  # NPC at 303 is left of aim 525
        self.assertEqual(second.point, (303, 194))
        self.assertEqual(second.name, "vendor_side_left")
        self.assertEqual(search.attempted_room, (10, 12))
        # Proposal alone never counts a delivered side step.
        self.assertEqual(search.steps, ())
        self.assertEqual(search.retreat_sent, 0)

        # Holding the same proposal keeps the exact point for Route.propose.
        third = search.update(.3, **base(marker=marker(305, 195)))
        self.assert_only_lateral(third)
        self.assertEqual((third.kind, third.move, third.point),
                         ("side", "left", (303, 194)))
        self.assertEqual(search.steps, ())

    def test_stale_unstable_or_wrong_name_marker_never_moves(self):
        search = VendorSearch()
        self.assertEqual(search.update(0., **base(marker=marker())).kind, "wait")
        # Outside MARKER_WINDOW is a new first sighting, not confirmation.
        stale = search.update(MARKER_WINDOW + .01, **base(marker=marker()))
        self.assertEqual(stale.kind, "wait")
        self.assertIsNone(search.attempted_room)
        # Two consecutive mismatches fail open/stop waiting instead of looping.
        drift = search.update(3., **base(marker=marker(360, 194)))
        self.assertEqual(drift.kind, "idle")
        self.assertIsNone(search.attempted_room)
        # It may start verifying again, but still never acts on one frame.
        self.assertEqual(search.update(3.2, **base(marker=marker(420, 194))).kind, "wait")
        self.assertEqual(search.update(3.4, **base(marker=marker(480, 194))).kind, "wait")
        self.assertEqual(search.update(3.6, **base(marker=marker(540, 194))).kind, "idle")
        self.assertIsNone(search.attempted_room)
        # Wrong shop name or out-of-frame coordinates are rejected outright.
        for bad in (marker(name="其他商店"), Marker(0, 194), Marker(303, 720)):
            fresh = VendorSearch()
            self.assertEqual(fresh.update(0., **base(marker=bad)).kind, "idle")
            self.assertEqual(fresh.update(.2, **base(marker=bad)).kind, "idle")
            self.assertIsNone(fresh.attempted_room)

    def test_direction_and_aligned_no_prompt_consume_room_once(self):
        right = VendorSearch()
        self.assertEqual(right.update(0., **base(marker=marker(900, 180))).kind, "wait")
        step = right.update(.2, **base(marker=marker(900, 180)))
        self.assertEqual((step.kind, step.move, step.point, step.name),
                         ("side", "right", (900, 180), "vendor_side_right"))

        aligned = VendorSearch()
        self.assertEqual(aligned.update(0., **base(marker=marker(500, 190))).kind, "wait")
        done = aligned.update(.2, **base(marker=marker(500, 190)))
        self.assertEqual(done.kind, "done")
        self.assertEqual(done.reason, "aligned_no_prompt")
        self.assertEqual(aligned.steps, ())
        self.assertEqual(aligned.attempted_room, (10, 12))
        # Once consumed, the same room never re-enters the state machine.
        for t in (.4, .6, 1., 5.):
            self.assertEqual(aligned.update(t, **base(marker=marker(300, 190))).kind, "idle")

    def test_delivered_step_progress_and_next_step(self):
        search = VendorSearch()
        search.update(0., **base(marker=marker()))
        side = search.update(.2, **base(marker=marker()))
        self.assertEqual(side.move, "left")
        self.assertTrue(search.recorded_side("left", .25, side.point))
        self.assertEqual(search.steps, ("left",))
        # Duplicate record calls cannot double count an already delivered step.
        self.assertFalse(search.recorded_side("left", .26, side.point))
        self.assertEqual(search.steps, ("left",))
        # 303 -> 330 reduces distance to aim 525 by 27 px: clear progress.
        wait = search.update(.5, **base(marker=marker(330, 194)))
        self.assertEqual(wait.kind, "wait")
        self.assertEqual(search.steps, ("left",))
        # The next step also needs two fresh frames.
        second = search.update(.7, **base(marker=marker(330, 194)))
        self.assertEqual((second.kind, second.move, second.point),
                         ("side", "left", (330, 194)))
        self.assertTrue(search.recorded_side("left", .75, second.point))
        self.assertEqual(search.steps, ("left", "left"))

    def test_no_progress_retreats_exactly_the_delivered_steps(self):
        search = VendorSearch()
        search.update(0., **base(marker=marker()))
        side = search.update(.2, **base(marker=marker()))
        search.recorded_side("left", .25, side.point)
        # Same marker position after a delivered step: no visible progress.
        retreat = search.update(.5, **base(marker=marker()))
        self.assertEqual((retreat.kind, retreat.move, retreat.point, retreat.name),
                         ("retreat", "right", (640, 360), "vendor_back_right"))
        self.assertEqual(search.phase, "retreat")
        self.assertEqual(search.retreat_sent, 0)  # proposal is not delivery
        # Repeated observation yields the same bounded retreat proposal.
        again = search.update(.7, **base(marker=marker()))
        self.assertEqual((again.kind, again.move, again.name),
                         ("retreat", "right", "vendor_back_right"))
        self.assertEqual(search.retreat_sent, 0)
        self.assertTrue(search.recorded_retreat("right", .75))
        self.assertEqual(search.retreat_sent, 1)
        self.assertEqual(search.phase, "done")
        # Same room never restarts after retreating to the original path.
        for t in (.8, 1., 2., 10.):
            self.assertEqual(search.update(t, **base(marker=marker())).kind, "idle")
            self.assertEqual(search.steps, ("left",))

    def test_progress_threshold_is_enforced(self):
        search = VendorSearch()
        search.update(0., **base(marker=marker(303)))
        side = search.update(.2, **base(marker=marker(303)))
        search.recorded_side("left", .25, side.point)
        # 303 -> 303 + MIN_PROGRESS - 1 is not "obvious progress".
        shy = marker(303 + MIN_PROGRESS - 1, 194)
        retreat = search.update(.5, **base(marker=shy))
        self.assertEqual(retreat.kind, "retreat")
        self.assertEqual(retreat.reason, "no_progress")
        # Exactly MIN_PROGRESS toward the aim is accepted.
        ok = VendorSearch()
        ok.update(0., **base(marker=marker(303)))
        ok.recorded_side("left", .25, ok.update(.2, **base(marker=marker(303))).point)
        progressed = marker(303 + MIN_PROGRESS, 194)
        self.assertEqual(ok.update(.5, **base(marker=progressed)).kind, "wait")

    def test_blocked_feedback_and_missing_marker_trigger_retreat(self):
        def started():
            s = VendorSearch()
            s.update(0., **base(marker=marker()))
            d = s.update(.2, **base(marker=marker()))
            s.recorded_side("left", .25, d.point)
            return s
        blocked = started()
        blocked.note_feedback(stale_side=True)
        d = blocked.update(.5, **base(marker=marker(400, 194)))
        self.assertEqual((d.kind, d.move, d.reason), ("retreat", "right", "step_blocked"))
        missing = started()
        d = missing.update(.5, **base(marker=None))
        self.assertEqual((d.kind, d.move, d.reason), ("retreat", "right", "marker_missing"))
        # Stale feedback on an idle search never creates a movement.
        idle = VendorSearch()
        idle.note_feedback(still=True)
        self.assertFalse(idle.active)
        self.assertEqual(idle.update(0., **base(marker=None)).kind, "idle")

    def test_max_steps_bound_and_bounded_opposite_retreat(self):
        search = VendorSearch()
        t = 0.
        search.update(t, **base(marker=marker(300)))
        t += .2
        side = search.update(t, **base(marker=marker(300)))
        search.recorded_side(side.move, t, side.point)
        positions = (360, 420)  # 300->360 (60 progress), 360->420 (60 progress)
        for x in positions:
            t += .2
            self.assertEqual(search.update(t, **base(marker=marker(x))).kind, "wait")
            t += .2
            side = search.update(t, **base(marker=marker(x)))
            self.assertEqual(side.kind, "side")
            search.recorded_side(side.move, t, side.point)
        self.assertEqual(len(search.steps), MAX_SIDE_STEPS)
        # A third progress still cannot authorize a fourth side step.
        t += .2
        retreat = search.update(t, **base(marker=marker(480)))
        self.assertEqual(retreat.kind, "retreat")
        self.assertEqual(retreat.reason, "step_limit")
        self.assertEqual(search.retreat, ("right", "right", "right"))
        # Only delivered retreat steps count.
        for expected in ("right", "right", "right"):
            self.assertEqual(search.retreat[0], expected)
            self.assertFalse(search.recorded_retreat("left", t))
            self.assertTrue(search.recorded_retreat(expected, t))
            t += .1
        self.assertEqual(search.retreat_sent, MAX_SIDE_STEPS)
        self.assertEqual(search.phase, "done")
        self.assertFalse(search.recorded_retreat("right", t))
        self.assertEqual(search.update(t + .2, **base(marker=marker(300))).kind, "idle")

    def test_unsafe_states_cancel_without_retreat_or_f(self):
        def active():
            s = VendorSearch()
            s.update(0., **base(marker=marker()))
            side = s.update(.2, **base(marker=marker()))
            s.recorded_side(side.move, .25, side.point)
            self.assertTrue(s.active)
            return s
        cases = (
            ("foreground", dict(background=False)),
            ("disabled", dict(enabled=False)),
            ("stage", dict(stage_doors=False)),
            ("vendor", dict(vendor=True)),
            ("shop_exit", dict(left_shop=True)),
            ("menu", dict(menu=True)),
            ("battle", dict(battle=True)),
            ("room_change", dict(live_room=(11, 12))),
            ("confirmed_mismatch", dict(confirmed_room=(4, 12))),
        )
        for label, overrides in cases:
            with self.subTest(case=label):
                search = active()
                decision = search.update(.5, **base(marker=marker(400), **overrides))
                self.assert_only_lateral(decision)
                self.assertEqual(decision.kind, "done")
                self.assertEqual(decision.move, "")
                self.assertFalse(search.active)
                self.assertEqual(search.retreat, ())
                # No retry loop in the same room after cancellation.
                self.assertEqual(search.update(.7, **base(marker=marker())).kind, "idle")

    def test_existing_vendor_prompt_hands_off_without_side_step_or_f(self):
        fresh = VendorSearch()
        handoff = fresh.update(0., **base(marker=marker(), vendor_prompt=True))
        self.assert_only_lateral(handoff)
        self.assertEqual(handoff.kind, "handoff")
        self.assertEqual(handoff.move, "")
        self.assertIsNone(fresh.attempted_room)
        self.assertEqual(fresh.steps, ())
        # If the existing prompt goes away, normal two-frame verification resumes.
        self.assertEqual(fresh.update(.2, **base(marker=marker())).kind, "wait")
        self.assertEqual(fresh.update(.4, **base(marker=marker())).kind, "side")
        # A prompt appearing mid-attempt stops the move without touching F.
        fresh.recorded_side("left", .45, (303, 194))
        handoff = fresh.update(.6, **base(marker=marker(420), vendor_prompt=True))
        self.assertEqual(handoff.kind, "handoff")
        self.assertEqual(handoff.move, "")
        self.assertEqual(fresh.phase, "done")
        self.assertEqual(fresh.retreat, ())

    def test_vendor_prompt_during_retreat_stops_without_further_moves(self):
        search = VendorSearch()
        search.update(0., **base(marker=marker()))
        side = search.update(.2, **base(marker=marker()))
        search.recorded_side("left", .25, side.point)
        self.assertEqual(search.update(.5, **base(marker=marker())).kind, "retreat")
        handoff = search.update(.7, **base(marker=marker(), vendor_prompt=True))
        self.assertEqual(handoff.kind, "handoff")
        self.assertEqual(handoff.move, "")
        self.assertFalse(search.active)

    def test_eligibility_requires_new_confirmed_shop_room_and_auto_shop(self):
        cases = (
            ("room_2_12", dict(room=(2, 12), confirmed_room=(2, 12), live_room=(2, 12))),
            ("room_11_12", dict(room=(11, 12), confirmed_room=(11, 12), live_room=(11, 12))),
            ("room_10_8", dict(room=(10, 8), confirmed_room=(10, 8), live_room=(10, 8))),
            ("unconfirmed", dict(confirmed_room=None)),
            ("live_mismatch", dict(live_room=(11, 12))),
            ("foreground", dict(background=False)),
            ("disabled", dict(enabled=False)),
        )
        for label, overrides in cases:
            with self.subTest(case=label):
                search = VendorSearch()
                self.assertEqual(search.update(0., **base(marker=marker(), **overrides)).kind, "idle")
                self.assertEqual(search.update(.2, **base(marker=marker(), **overrides)).kind, "idle")
                self.assertIsNone(search.attempted_room)
        for room in SHOP_ROOMS:
            search = VendorSearch()
            kwargs = dict(room=room, confirmed_room=room, live_room=room)
            self.assertEqual(search.update(0., **base(marker=marker(), **kwargs)).kind, "wait")
            self.assertEqual(search.update(.2, **base(marker=marker(), **kwargs)).kind, "side")

    def test_once_per_room_is_per_room_and_survives_clone_or_carry(self):
        search = VendorSearch()
        search.update(0., **base(marker=marker()))
        search.update(.2, **base(marker=marker()))
        # Clone keeps the live attempt/proposal for same-room renewal.
        clone = search.clone()
        self.assertEqual((clone.phase, clone.proposal, clone.attempted_room),
                         (search.phase, search.proposal, search.attempted_room))
        clone.update(.3, **base(marker=marker(420)))
        self.assertNotEqual(clone.proposal, search.proposal)
        # Native reset carries only the once-per-room guard, not live proposals.
        carried = search.carry_memory()
        self.assertEqual(carried.phase, "idle")
        self.assertEqual(carried.proposal, None)
        self.assertEqual(carried.attempted_room, (10, 12))
        for t in (0., .2):
            self.assertEqual(carried.update(t, **base(marker=marker())).kind, "idle")
        # The other shop room is a different room and may be tried once.
        other = dict(room=(4, 12), confirmed_room=(4, 12), live_room=(4, 12))
        self.assertEqual(carried.update(.4, **base(marker=marker(), **other)).kind, "wait")
        self.assertEqual(carried.update(.6, **base(marker=marker(), **other)).kind, "side")
        # A fresh search in 10/12 can also run once (separate stay).
        fresh = VendorSearch()
        self.assertEqual(fresh.update(0., **base(marker=marker())).kind, "wait")
        self.assertEqual(fresh.update(.2, **base(marker=marker())).kind, "side")

    def test_side_step_point_moves_toward_npc_and_resets_on_large_marker_shift(self):
        search = VendorSearch()
        search.update(0., **base(marker=marker(303)))
        side = search.update(.2, **base(marker=marker(303)))
        self.assertEqual(side.point, (303, 194))
        # A small jitter keeps the pending point for Route.propose matching.
        kept = search.update(.3, **base(marker=marker(310, 196)))
        self.assertEqual(kept.point, (303, 194))
        # A large shift asks for a fresh two-frame marker confirmation.
        shifted = search.update(.4, **base(marker=marker(430, 194)))
        self.assertEqual(shifted.kind, "wait")
        self.assertEqual(search.steps, ())
        confirmed = search.update(.6, **base(marker=marker(430, 194)))
        self.assertEqual((confirmed.kind, confirmed.move, confirmed.point),
                         ("side", "left", (430, 194)))


if __name__ == "__main__":
    unittest.main()
