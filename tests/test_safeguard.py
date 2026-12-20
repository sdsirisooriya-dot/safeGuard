"""Unit tests - no camera, model, Arduino or internet needed.
Run:  python -m unittest discover tests -v
"""
import copy
import math
import os
import sys
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from safeguard.config import DEFAULTS, _wrap, load_config                     # noqa: E402
from safeguard.pose import analyze_pose, in_ignore_zone, area_at, zone_points, zone_name, \
    L_HIP, R_HIP                                                                            # noqa: E402
from safeguard.fall_logic import People, Person, NORMAL, POSSIBLE, ASKING, EMERGENCY, SAFE  # noqa: E402
from safeguard.app import _copy_zone, _rename_zone, draw_people                              # noqa: E402

# Upright skeleton, unit height, origin at the feet centre (y up = negative)
UPRIGHT = {
    0: (0, -0.93), 1: (-0.02, -0.95), 2: (0.02, -0.95), 3: (-0.05, -0.94), 4: (0.05, -0.94),
    5: (-0.12, -0.80), 6: (0.12, -0.80), 7: (-0.15, -0.65), 8: (0.15, -0.65),
    9: (-0.16, -0.50), 10: (0.16, -0.50), 11: (-0.08, -0.50), 12: (0.08, -0.50),
    13: (-0.08, -0.27), 14: (0.08, -0.27), 15: (-0.08, 0.0), 16: (0.08, 0.0)}


def body(x, y, h, tilt_deg=0.0, hand_up=False, conf=0.9, arms=None, hide=()):
    """tilt 0 = standing, 90 = lying on the floor. (x, y) = feet position in pixels.
    arms: None, 'wide' (stretched out sideways) or 'overhead' (big yawn stretch).
    hide: keypoint indices the camera can't see (confidence 0)."""
    a = math.radians(tilt_deg)
    k = np.zeros((17, 2), np.float32)
    pts = dict(UPRIGHT)
    if arms == 'wide':
        pts.update({7: (-0.45, -0.80), 8: (0.45, -0.80), 9: (-0.85, -0.82), 10: (0.85, -0.82)})
    elif arms == 'overhead':
        pts.update({7: (-0.20, -1.02), 8: (0.20, -1.02), 9: (-0.25, -1.22), 10: (0.25, -1.22)})
    if hand_up:
        pts[10] = (0.15, -1.15)                     # right wrist far above the head (standing frame)
        pts[8] = (0.15, -0.98)
    for i, (px, py) in pts.items():
        rx = px * math.cos(a) - py * math.sin(a)
        ry = px * math.sin(a) + py * math.cos(a)
        k[i] = (x + rx * h, y + ry * h)
    if hand_up and tilt_deg > 45:
        # lying person lifting an arm straight up toward the ceiling (= up in the image)
        sx, sy = k[6]
        k[8] = (sx, sy - 0.22 * h)
        k[10] = (sx, sy - 0.45 * h)
    c = np.full(17, conf, np.float32)
    for i in hide:
        c[i] = 0.0
        k[i] = (0, 0)
    vis = k[c > 0] if (c > 0).sum() else k
    box = np.array([vis[:, 0].min(), vis[:, 1].min(), vis[:, 0].max(), vis[:, 1].max()])
    return k, c, box
    box = np.array([k[:, 0].min(), k[:, 1].min(), k[:, 0].max(), k[:, 1].max()])
    return k, c, box


def cfg():
    c = copy.deepcopy(DEFAULTS)
    c['voice']['repeat'] = 4
    return _wrap(c)


class Sim:
    """Feeds poses to one Person at 15 fps with a fake clock."""
    def __init__(self, c=None):
        self.cfg = c or cfg()
        self.p = Person(1, 0.0)
        self.t = 0.0
        self.events = []

    def run(self, seconds, x=320, y=400, h=300, tilt=0.0, hand=False, zone=False, fps=15):
        for _ in range(int(seconds * fps)):
            k, c, b = body(x, y, h, tilt, hand)
            pose = analyze_pose(k, c, b, self.cfg['detection'])
            for e in self.p.update(pose, self.t, self.cfg, in_zone=zone):
                self.events.append((round(self.t, 2), e))
            self.t += 1.0 / fps
        return self.p.state

    def names(self):
        return [e for _, e in self.events]


class PoseTests(unittest.TestCase):
    def test_standing_is_not_fallen(self):
        k, c, b = body(320, 450, 350, 0)
        self.assertFalse(analyze_pose(k, c, b, cfg()['detection'])['is_fallen'])

    def test_lying_is_fallen(self):
        k, c, b = body(150, 400, 350, 90)
        p = analyze_pose(k, c, b, cfg()['detection'])
        self.assertTrue(p['is_fallen'])
        self.assertLess(p['torso_angle'], 20)

    def test_leaning_20deg_is_not_fallen(self):
        k, c, b = body(320, 450, 350, 20)
        self.assertFalse(analyze_pose(k, c, b, cfg()['detection'])['is_fallen'])

    def test_hand_raise_standing(self):
        k, c, b = body(320, 450, 350, 0, hand_up=True)
        self.assertTrue(analyze_pose(k, c, b, cfg()['detection'])['hand_raised'])

    def test_lying_on_side_is_not_hand_raise(self):
        k, c, b = body(150, 400, 350, 90)
        self.assertFalse(analyze_pose(k, c, b, cfg()['detection'])['hand_raised'])
        k, c, b = body(150, 400, 350, -90)
        self.assertFalse(analyze_pose(k, c, b, cfg()['detection'])['hand_raised'])

    def test_lying_arm_lifted_is_hand_raise(self):
        k, c, b = body(150, 400, 350, 90, hand_up=True)
        self.assertTrue(analyze_pose(k, c, b, cfg()['detection'])['hand_raised'])

    def test_low_confidence_points_ignored(self):
        k, c, b = body(320, 450, 350, 0)
        c[:] = 0.05
        p = analyze_pose(k, c, b, cfg()['detection'])
        self.assertIsNotNone(p)                      # falls back to the box
        self.assertFalse(p['is_fallen'])

    def test_ignore_zone(self):
        zone = [[0.5, 0.5], [1.0, 0.5], [1.0, 1.0], [0.5, 1.0]]
        self.assertTrue(in_ignore_zone(500, 400, 640, 480, [zone]))
        self.assertFalse(in_ignore_zone(100, 100, 640, 480, [zone]))


class NamedZoneTests(unittest.TestCase):
    """Zones can optionally carry a name (--zones), used by behaviour/presence tracking
    to say WHICH area a person is in. Old, bare [[x,y],...] zones must keep working
    exactly as before - unnamed just means "General area"."""
    BARE = [[0.5, 0.5], [1.0, 0.5], [1.0, 1.0], [0.5, 1.0]]            # bottom-right quadrant
    NAMED = {'name': 'Bed', 'points': [[0.0, 0.0], [0.5, 0.0], [0.5, 0.5], [0.0, 0.5]]}  # top-left

    def test_bare_zone_still_suppresses_falls(self):
        self.assertTrue(in_ignore_zone(500, 400, 640, 480, [self.BARE]))

    def test_named_zone_also_suppresses_falls(self):
        self.assertTrue(in_ignore_zone(100, 100, 640, 480, [self.NAMED]))

    def test_area_at_returns_the_zones_name(self):
        self.assertEqual(area_at(100, 100, 640, 480, [self.NAMED]), 'Bed')

    def test_area_at_defaults_to_general_area_outside_any_zone(self):
        # (639, 0) sits in the top-right quadrant - outside both BARE (bottom-right) and
        # NAMED (top-left)
        self.assertEqual(area_at(639, 0, 640, 480, [self.BARE, self.NAMED]), 'General area')
        self.assertEqual(area_at(639, 0, 640, 480, [self.BARE, self.NAMED], default='x'), 'x')

    def test_area_at_treats_an_unnamed_zone_as_general_area(self):
        self.assertEqual(area_at(500, 400, 640, 480, [self.BARE]), 'General area')

    def test_zone_points_and_name_handle_both_shapes(self):
        self.assertEqual(zone_points(self.BARE), self.BARE)
        self.assertIsNone(zone_name(self.BARE))
        self.assertEqual(zone_points(self.NAMED), self.NAMED['points'])
        self.assertEqual(zone_name(self.NAMED), 'Bed')

    def test_copy_zone_is_a_deep_copy_that_keeps_shape(self):
        bare_copy = _copy_zone(self.BARE)
        self.assertEqual(bare_copy, self.BARE)
        self.assertIsNot(bare_copy, self.BARE)
        named_copy = _copy_zone(self.NAMED)
        self.assertEqual(named_copy, self.NAMED)
        self.assertIsNot(named_copy['points'], self.NAMED['points'])

    def test_rename_zone_gives_a_bare_zone_a_name(self):
        zones = [_copy_zone(self.BARE)]
        _rename_zone(zones, 0, 'Desk')
        self.assertEqual(zone_name(zones[0]), 'Desk')
        self.assertEqual(zone_points(zones[0]), self.BARE)

    def test_rename_zone_can_rename_an_already_named_zone(self):
        zones = [_copy_zone(self.NAMED)]
        _rename_zone(zones, 0, 'Bedroom')
        self.assertEqual(zone_name(zones[0]), 'Bedroom')

    def test_rename_zone_with_blank_name_reverts_to_a_bare_zone(self):
        zones = [_copy_zone(self.NAMED)]
        _rename_zone(zones, 0, '')
        self.assertIsNone(zone_name(zones[0]))
        self.assertEqual(zone_points(zones[0]), self.NAMED['points'])
        self.assertNotIsInstance(zones[0], dict)


class DrawPeopleTests(unittest.TestCase):
    """draw_people() puts the on-screen overlay on the video frame: a name/state line
    always, plus a second "area - activity" line when behaviour tracking has something to
    show (app.py's monitor() builds that 5-item info tuple from person.area/person.activity
    - see track_behavior()), and a third technical debug line only when ui.debug_overlay
    is on. No face/model/camera needed - this only touches cv2 drawing calls."""

    class _Det:
        def __init__(self, kpts, conf):
            self.kpts, self.conf = kpts, conf

    def _frame_and_det(self):
        k, c, b = body(320, 450, 350)
        return np.zeros((480, 640, 3), np.uint8), self._Det(k, c)

    def test_draws_without_crashing_when_nothing_is_tracked(self):
        img, det = self._frame_and_det()
        draw_people(img, [det], [None], False)   # must not raise

    def test_draws_the_behavior_line_when_present(self):
        img, det = self._frame_and_det()
        info = ("#7 Peter - Safe", (0, 255, 0), (320, 420), '', "Desk - sitting (reading)")
        draw_people(img, [det], [info], False)
        self.assertGreater(np.count_nonzero(img), 0, "drawing should have changed some pixels")

    def test_works_without_a_behavior_line_too(self):
        img, det = self._frame_and_det()
        info = ("#7 Peter - Safe", (0, 255, 0), (320, 420), '', None)
        draw_people(img, [det], [info], False)   # must not raise
        self.assertGreater(np.count_nonzero(img), 0)

    def test_no_dot_or_line_is_drawn_on_the_face(self):
        """Keypoints 0-4 (nose, eyes, ears) still feed the fall/head-angle math in
        pose.py exactly as before, but nothing is ever drawn there on screen - see
        safeguard.media.FACE_KPTS."""
        img, det = self._frame_and_det()
        info = ("#7 Peter - Safe", (0, 255, 0), (320, 420), '', None)
        draw_people(img, [det], [info], False)
        nx, ny = int(det.kpts[0][0]), int(det.kpts[0][1])        # nose
        face_patch = img[max(0, ny - 6):ny + 7, max(0, nx - 6):nx + 7]
        self.assertEqual(np.count_nonzero(face_patch), 0,
                          "no line or dot should ever be drawn near a face keypoint")
        sx, sy = int(det.kpts[5][0]), int(det.kpts[5][1])        # left shoulder - still drawn
        body_patch = img[max(0, sy - 6):sy + 7, max(0, sx - 6):sx + 7]
        self.assertGreater(np.count_nonzero(body_patch), 0, "body keypoints should still be drawn")

    def test_debug_line_only_drawn_when_debug_is_on(self):
        info = ("#7 Peter - Safe", (0, 255, 0), (320, 420), 'torso=12 head=3', None)
        img_off, det1 = self._frame_and_det()
        draw_people(img_off, [det1], [info], False)
        img_on, det2 = self._frame_and_det()
        draw_people(img_on, [det2], [info], True)
        self.assertGreater(np.count_nonzero(img_on), np.count_nonzero(img_off),
                            "the extra debug line (and taller background box) should draw more pixels")


LEGS = (L_HIP, R_HIP, 13, 14, 15, 16)


def fallen(**kw):
    k, c, b = body(320, 450, 350, **kw)
    return analyze_pose(k, c, b, cfg()['detection'])['is_fallen']


class StretchTests(unittest.TestCase):
    """Stretching / yawning / arms out must never look like a fall."""
    def test_standing_arms_wide(self):
        self.assertFalse(fallen(arms='wide'))

    def test_standing_arms_overhead(self):
        self.assertFalse(fallen(arms='overhead'))

    def test_upper_body_only_arms_wide(self):          # sitting close to the webcam
        self.assertFalse(fallen(arms='wide', hide=LEGS))

    def test_upper_body_only_arms_down(self):
        self.assertFalse(fallen(hide=LEGS))

    def test_upper_body_only_overhead(self):
        self.assertFalse(fallen(arms='overhead', hide=LEGS))

    def test_mostly_hidden_arms_wide_box(self):        # almost no keypoints, wide box
        self.assertFalse(fallen(arms='wide', hide=(0, 1, 2, 3, 4) + LEGS))

    def test_leaning_and_stretching(self):
        self.assertFalse(fallen(arms='wide', tilt_deg=25))

    def test_lying_with_arms_wide_still_fall(self):
        self.assertTrue(fallen(arms='wide', tilt_deg=90))

    def test_lying_legs_hidden_still_fall(self):       # blanket / table hides the legs
        self.assertTrue(fallen(tilt_deg=90, hide=LEGS))

    def test_lying_other_side_legs_hidden(self):
        self.assertTrue(fallen(tilt_deg=-90, hide=LEGS))

    def test_ten_seconds_of_stretching_never_asks(self):
        s = Sim()
        s.run(2, tilt=0)
        for _ in range(5):
            for arms in ('wide', 'overhead'):
                for _ in range(15):
                    k, c, b = body(320, 400, 300, 0, arms=arms, hide=LEGS)
                    pose = analyze_pose(k, c, b, s.cfg['detection'])
                    s.events += [(s.t, e) for e in s.p.update(pose, s.t, s.cfg)]
                    s.t += 1 / 15
        self.assertEqual(s.p.state, NORMAL)
        self.assertNotIn('FALL', s.names())


class FallStateTests(unittest.TestCase):
    def test_sudden_fall_then_sos(self):
        s = Sim()
        s.run(3, tilt=0)                             # standing
        s.run(0.3, tilt=45, y=450)                   # falling fast
        s.run(2.5, tilt=90, y=480)                   # on the floor
        self.assertIn('IMPACT', s.names())
        self.assertEqual(s.p.state, ASKING)
        self.assertIn('ASK', s.names())
        s.run(10, tilt=90, y=480)
        self.assertEqual(s.p.state, EMERGENCY)
        self.assertEqual(s.names().count('SOS'), 1)  # exactly one SOS

    def test_slow_lie_down_waits_longer(self):
        s = Sim()
        s.run(3, tilt=0)
        for t in range(0, 91, 3):                    # ~4 s gentle lie-down (2 frames per step)
            s.run(2 / 15, tilt=t, y=400 + t * 0.2)
        s.run(1.0, tilt=90, y=420)
        self.assertNotIn('IMPACT', s.names())
        self.assertEqual(s.p.state, POSSIBLE)        # a fast fall would already be asking       # a fast fall would already be asking
        s.run(3.0, tilt=90, y=420)
        self.assertEqual(s.p.state, ASKING)

    def test_single_glitch_frames_never_alarm(self):
        s = Sim()
        for _ in range(40):
            s.run(1 / 15, tilt=90)                   # one bad frame
            s.run(0.4, tilt=0)
        self.assertNotIn(s.p.state, (ASKING, EMERGENCY))
        self.assertNotIn('SOS', s.names())

    def test_hand_raise_cancels_alarm(self):
        s = Sim()
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(14, tilt=90, y=480)
        self.assertEqual(s.p.state, EMERGENCY)
        s.run(1.0, tilt=90, y=480, hand=True)
        self.assertEqual(s.p.state, SAFE)
        self.assertIn('RESPONDED', s.names())

    def test_hand_confirm_tolerates_occasional_missed_frames(self):
        """A real pose model drops the odd frame even while a hand genuinely stays raised
        (motion blur, a wrist dipping just under the confidence floor for one frame) -
        especially on a slower PC running at only a few FPS, where one missed frame is a
        much bigger time gap than at 15 FPS. Confirming on an unbroken streak (the old
        implementation, with only a 0.3s grace for a single dropped frame) could take far
        longer than hand_hold_time to register under exactly this kind of real-world noise,
        or never register before the next SOS reminder - which is the "doesn't detect right
        away" / "keeps asking again" complaint this test guards against. The majority-vote
        window should still confirm promptly despite a dropped detection on every 3rd
        sample (each gap ~0.5s - well past that old 0.3s grace)."""
        s = Sim()
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(14, tilt=90, y=480)
        self.assertEqual(s.p.state, EMERGENCY)
        t = s.t
        for i in range(12):                      # 3s at ~4 fps - a genuinely-held hand
            raised = (i % 3) != 2                # every 3rd sample is a missed detection
            k, c, b = body(320, 480, 300, 90, raised)
            pose = analyze_pose(k, c, b, s.cfg['detection'])
            for e in s.p.update(pose, t, s.cfg, in_zone=False):
                s.events.append((round(t, 2), e))
            if s.p.state == SAFE:
                break
            t += 0.25
        s.t = t
        self.assertEqual(s.p.state, SAFE)
        self.assertIn('RESPONDED', s.names())

    def test_brief_hand_flicker_does_not_cancel(self):
        s = Sim()
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(3, tilt=90, y=480)
        self.assertEqual(s.p.state, ASKING)
        s.run(0.2, tilt=90, y=480, hand=True)        # 3 frames of noise
        self.assertEqual(s.p.state, ASKING)

    def test_getting_up_does_not_stop_countdown(self):
        s = Sim()
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(3, tilt=90, y=480)
        self.assertEqual(s.p.state, ASKING)
        s.run(15, tilt=0)                            # stands up but never confirms
        self.assertEqual(s.p.state, EMERGENCY)
        self.assertIn('SOS', s.names())
        self.assertNotIn('RECOVERED', s.names())

    def test_standing_hand_raise_confirms(self):
        s = Sim()
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(14, tilt=90, y=480)
        s.run(3, tilt=0)                             # up, alarm still on
        self.assertEqual(s.p.state, EMERGENCY)
        s.run(1.0, tilt=0, hand=True)                # raises hand while standing
        self.assertIn('RESPONDED', s.names())
        s.run(3, tilt=0)
        self.assertEqual(s.p.state, NORMAL)

    def test_old_behaviour_optional(self):
        c = cfg()
        c['alert']['require_confirmation'] = False
        s = Sim(c)
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(14, tilt=90, y=480)
        s.run(3, tilt=0)
        self.assertEqual(s.p.state, NORMAL)
        self.assertIn('RECOVERED', s.names())

    def test_out_of_view_still_sos(self):
        s = Sim()
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(3, tilt=90, y=480)
        self.assertEqual(s.p.state, ASKING)
        ev = s.p.tick_unseen(s.t + 12, s.cfg)        # walked out of the camera view
        self.assertEqual(ev, ['SOS'])
        self.assertEqual(s.p.state, EMERGENCY)

    def test_reminders(self):
        c = cfg()
        c['alert']['reminder_interval'] = 5
        s = Sim(c)
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(30, tilt=90, y=480)
        self.assertGreaterEqual(s.names().count('REMIND'), 3)

    def test_zone_suppresses(self):
        s = Sim()
        s.run(2, tilt=0)
        s.run(20, tilt=90, zone=True)
        self.assertNotIn('SOS', s.names())

    def test_safe_hold_then_asks_again(self):
        c = cfg()
        c['alert']['safe_hold_time'] = 5
        s = Sim(c)
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(3, tilt=90, y=480)
        s.run(1, tilt=90, y=480, hand=True)
        self.assertEqual(s.p.state, SAFE)
        s.run(12, tilt=90, y=480)
        self.assertIn(s.p.state, (ASKING, EMERGENCY))


class AskAgainTests(unittest.TestCase):
    def test_asks_repeatedly_and_on_every_new_fall(self):
        s = Sim()
        s.run(2, tilt=0)
        s.run(0.3, tilt=45)
        s.run(14, tilt=90, y=480)                    # countdown + 4 s of emergency
        first = s.names().count('ASK')
        self.assertGreaterEqual(first, 2)            # repeated, not just once
        s.run(1, tilt=90, y=480, hand=True)          # confirms OK
        s.run(3, tilt=0)                             # gets up -> normal
        self.assertEqual(s.p.state, NORMAL)
        n = len(s.events)
        s.run(0.3, tilt=45)                          # SECOND fall
        s.run(3, tilt=90, y=480)
        self.assertIn('ASK', [e for _, e in s.events[n:]])


class VoiceTests(unittest.TestCase):
    def test_every_sentence_is_spoken(self):
        from safeguard.media import Voice
        said = []
        v = Voice(dict(DEFAULTS['voice'], enabled=False))
        v.cfg = dict(v.cfg, enabled=True)
        v._engines = lambda: [lambda text: said.append(text)]
        threading.Thread(target=v._run, daemon=True).start()
        for i in range(3):
            v.say(f"Are you okay? {i}")
            time.sleep(0.1)
        self.assertEqual(len(said), 3)


class PeopleTests(unittest.TestCase):
    def test_reid_keeps_state_after_id_switch(self):
        c = cfg()
        ppl = People(c)
        p = ppl.get_or_create(5, (300, 400), 300, 0.0)
        p.center = (300, 400)
        p.state = ASKING
        p.last_seen = 0.0
        q = ppl.get_or_create(9, (320, 410), 300, 1.0)     # tracker switched id
        self.assertIs(p, q)
        self.assertEqual(q.pid, 9)
        self.assertNotIn(5, ppl.people)

    def test_no_reid_for_normal_people(self):
        ppl = People(cfg())
        p = ppl.get_or_create(5, (300, 400), 300, 0.0)
        p.center = (300, 400)
        q = ppl.get_or_create(9, (320, 410), 300, 1.0)
        self.assertIsNot(p, q)

    def test_confirm_all_and_ack(self):
        ppl = People(cfg())
        a = ppl.get_or_create(1, (0, 0), 100, 0)
        b = ppl.get_or_create(2, (500, 0), 100, 0)
        a.state, b.state = EMERGENCY, ASKING
        self.assertEqual(ppl.acknowledge('Mum'), 1)
        self.assertEqual(a.acked_by, 'Mum')
        self.assertEqual(ppl.confirm_safe_all(1.0), [1])
        self.assertFalse(ppl.any_emergency)

    def test_emergency_track_kept_longer(self):
        ppl = People(cfg())
        ppl.cfg['alert']['require_confirmation'] = False
        a = ppl.get_or_create(1, (0, 0), 100, 0)
        a.state = EMERGENCY
        n = ppl.get_or_create(2, (900, 900), 100, 0)
        ppl.prune(60)
        self.assertIn(1, ppl.people)
        self.assertNotIn(2, ppl.people)

    def test_unconfirmed_never_pruned(self):
        ppl = People(cfg())
        a = ppl.get_or_create(1, (0, 0), 100, 0)
        a.state = EMERGENCY
        ppl.prune(10_000)
        self.assertIn(1, ppl.people)


class FakeSerial:
    """Behaves like an Arduino running the v4 sketch; can be 'unplugged'."""
    gone = False

    def __init__(self, port, baud):
        if FakeSerial.gone:
            raise OSError(f"could not open port '{port}': FileNotFoundError")
        self.rx = []
        self.written = []
        self.unplugged = False
        self.lock = threading.Lock()
        FakeSerial.last = self

    def write(self, data):
        if self.unplugged:
            raise OSError("PermissionError(13, 'The device does not recognize the command.')")
        with self.lock:
            for line in data.decode().splitlines():
                self.written.append(line)
                if line == 'HELLO':
                    self.rx.append(b'SAFEGUARD READY v4\n')

    def readline(self):
        if self.unplugged:
            raise OSError("ClearCommError failed")
        with self.lock:
            if self.rx:
                return self.rx.pop(0)
        time.sleep(0.01)
        return b''

    def close(self):
        pass


class Port:
    device = 'COM10'
    description = 'Arduino Uno'
    manufacturer = 'Arduino'
    hwid = ''


class ArduinoLinkTests(unittest.TestCase):
    def test_reconnects_and_restores_alarm(self):
        from safeguard.arduino import ArduinoLink
        c = dict(DEFAULTS['arduino'], reconnect_interval=0.2, ping_interval=0.2)
        link = ArduinoLink(c, serial_factory=FakeSerial, list_ports=lambda: [Port()]).start()
        self.assertTrue(link.wait_connected(3))
        link.set_monitoring(True)
        link.set_alarm(True)
        time.sleep(0.4)
        first = FakeSerial.last
        self.assertIn('SOS_ALERT', first.written)
        first.unplugged = FakeSerial.gone = True       # USB drops
        time.sleep(0.5)
        self.assertFalse(link.connected)
        FakeSerial.gone = False                        # plugged back in -> new FakeSerial
        self.assertTrue(link.wait_connected(3))
        time.sleep(0.3)
        second = FakeSerial.last
        self.assertIsNot(first, second)
        self.assertIn('SOS_ALERT', second.written)     # alarm state re-sent after reconnect
        self.assertIn('PING', second.written)
        first.rx.append(b'SAFE_BUTTON\n')
        second.rx.append(b'SAFE_BUTTON\n')
        time.sleep(0.2)
        self.assertIn('SAFE_BUTTON', link.lines())
        link._stop.set()


class ConfigTests(unittest.TestCase):
    def test_env_overrides(self):
        os.environ['TELEGRAM_BOT_TOKEN'] = 'abc'
        os.environ['TELEGRAM_CHAT_IDS'] = '1, 2'
        try:
            c = load_config(None)
            self.assertEqual(c.telegram.token, 'abc')
            self.assertEqual(c.telegram.chat_ids, ['1', '2'])
            self.assertEqual(c.alert.timeout, 10)
        finally:
            del os.environ['TELEGRAM_BOT_TOKEN'], os.environ['TELEGRAM_CHAT_IDS']

    def test_example_config_is_valid(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'config.example.json')
        c = load_config(path)
        self.assertIn('detection', c)


class TelegramParseTests(unittest.TestCase):
    def test_commands_only_from_known_chats(self):
        from safeguard.notify import Telegram
        tg = Telegram(dict(DEFAULTS['telegram'], token='x', chat_ids=['42'], enabled=True))
        tg._handle_update({'message': {'text': '/pause 15', 'chat': {'id': 42}, 'from': {'first_name': 'Ana'}}})
        tg._handle_update({'message': {'text': '/ok', 'chat': {'id': 666}, 'from': {'first_name': 'X'}}})
        self.assertEqual(tg.pending_commands(), [('pause', '15', '42', 'Ana')])


if __name__ == '__main__':
    unittest.main()


class FieldIssueTests(unittest.TestCase):
    """Problems seen in the real room_safety.log from the user's PC."""

    def test_no_impact_spam_when_legs_come_and_go(self):
        s = Sim()
        for i in range(60):                          # 4 s: legs leave/enter the picture every few frames
            hide = LEGS if (i // 3) % 2 else ()
            k, c, b = body(320, 400, 300, 0, hide=hide)
            pose = analyze_pose(k, c, b, s.cfg['detection'])
            s.events += [(s.t, e) for e in s.p.update(pose, s.t, s.cfg)]
            s.t += 1 / 15
        self.assertNotIn('IMPACT', s.names())
        self.assertNotIn('FALL', s.names())

    def test_token_never_in_error_text(self):
        from safeguard.notify import Telegram
        tg = Telegram(dict(DEFAULTS['telegram'], token='123:SECRET', chat_ids=['1'], enabled=True))
        err = ("HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded with url: "
               "/bot123:SECRET/sendMessage (Caused by NameResolutionError(getaddrinfo failed))")
        self.assertNotIn('SECRET', tg._clean(err))
        self.assertIn('internet', tg._clean(err))
        self.assertNotIn('SECRET', tg._clean('400 Bad Request /bot123:SECRET/x'))

    def test_critical_alert_waits_for_internet(self):
        import safeguard.notify as n
        tg = n.Telegram(dict(DEFAULTS['telegram'], token='T', chat_ids=['1'], enabled=True,
                             critical_retry_minutes=5))
        calls = []

        def deliver(msg, cid):
            calls.append(time.time())
            if len(calls) < 9:                       # internet down for 8 attempts
                raise OSError('getaddrinfo failed')
        tg._deliver = deliver
        old = n.BACKOFF
        n.BACKOFF = (0.01,) * 3
        orig_sleep = n.time.sleep
        try:
            n.time.sleep = lambda s: orig_sleep(min(s, 0.01))     # make the 60 s waits instant
            msg = {'text': 'SOS', 'photo': None, 'video': None, 'buttons': None, 'chat_id': None,
                   'critical': True, 'queued_at': time.time()}
            tg._deliver_with_retry(msg, '1')
            self.assertEqual(len(calls), 9)          # kept going past the normal 3 retries
            self.assertIsNotNone(tg.last_ok)
            calls.clear()
            tg.last_ok = None
            tg._deliver_with_retry(dict(msg, critical=False), '1')
            self.assertEqual(len(calls), 4)          # normal message: gives up after BACKOFF
            self.assertIsNone(tg.last_ok)
        finally:
            n.BACKOFF = old
            n.time.sleep = orig_sleep
