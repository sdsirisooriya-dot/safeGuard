"""Unit tests for safeguard/behavior.py (standing/sitting/walking/lying/bending).
Run:  python -m unittest discover tests -v
"""
import copy
import math
import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))

from safeguard.config import DEFAULTS, _wrap                                      # noqa: E402
from safeguard.pose import analyze_pose, angle_3pt                                # noqa: E402
from safeguard.behavior import (classify_frame, knee_angle, BehaviorTracker,      # noqa: E402
                                 STANDING, SITTING, WALKING, RUNNING, JUMPING, LYING, BENDING)


def cfg():
    return _wrap(copy.deepcopy(DEFAULTS))


# Same upright skeleton test_safeguard.py uses (kept independent on purpose - see that
# file's own UPRIGHT/body() for the fall-detector's version of the same idea).
UPRIGHT = {
    0: (0, -0.93), 1: (-0.02, -0.95), 2: (0.02, -0.95), 3: (-0.05, -0.94), 4: (0.05, -0.94),
    5: (-0.12, -0.80), 6: (0.12, -0.80), 7: (-0.15, -0.65), 8: (0.15, -0.65),
    9: (-0.16, -0.50), 10: (0.16, -0.50), 11: (-0.08, -0.50), 12: (0.08, -0.50),
    13: (-0.08, -0.27), 14: (0.08, -0.27), 15: (-0.08, 0.0), 16: (0.08, 0.0)}


def standing(x=320, y=450, h=350, tilt_deg=0.0, conf=0.9, hide=()):
    """tilt 0 = standing, 90 = lying flat. (x, y) = feet position in pixels."""
    a = math.radians(tilt_deg)
    k = np.zeros((17, 2), np.float32)
    for i, (px, py) in UPRIGHT.items():
        rx = px * math.cos(a) - py * math.sin(a)
        ry = px * math.sin(a) + py * math.cos(a)
        k[i] = (x + rx * h, y + ry * h)
    c = np.full(17, conf, np.float32)
    for i in hide:
        c[i] = 0.0
        k[i] = (0, 0)
    box = np.array([k[:, 0].min(), k[:, 1].min(), k[:, 0].max(), k[:, 1].max()])
    return k, c, box


def seated(cx=320, hip_y=400, h=350, conf=0.9):
    """A seated person facing the camera: torso upright, but the thigh (hip->knee) is
    foreshortened almost flat in 2D (resting on a seat) while the shank (knee->ankle)
    still hangs down a full shin's length - a clean ~90 degree hip-knee-ankle bend,
    unlike standing's ~180 degree straight leg."""
    k = np.zeros((17, 2), np.float32)
    upper = {0: (0, -0.43), 1: (-0.02, -0.45), 2: (0.02, -0.45), 3: (-0.05, -0.44), 4: (0.05, -0.44),
             5: (-0.12, -0.30), 6: (0.12, -0.30), 7: (-0.15, -0.15), 8: (0.15, -0.15),
             9: (-0.16, 0.0), 10: (0.16, 0.0)}
    for i, (px, py) in upper.items():
        k[i] = (cx + px * h, hip_y + py * h)
    k[11] = (cx - 0.08 * h, hip_y)
    k[12] = (cx + 0.08 * h, hip_y)
    k[13] = (cx - 0.08 * h + 0.30 * h, hip_y + 0.02 * h)
    k[14] = (cx + 0.08 * h + 0.30 * h, hip_y + 0.02 * h)
    k[15] = (k[13][0], k[13][1] + 0.26 * h)
    k[16] = (k[14][0], k[14][1] + 0.26 * h)
    c = np.full(17, conf, np.float32)
    box = np.array([k[:, 0].min(), k[:, 1].min(), k[:, 0].max(), k[:, 1].max()])
    return k, c, box


class AngleHelperTests(unittest.TestCase):
    def test_straight_line_is_180(self):
        self.assertAlmostEqual(angle_3pt((0, -10), (0, 0), (0, 10)), 180.0, places=3)

    def test_right_angle_is_90(self):
        self.assertAlmostEqual(angle_3pt((10, 0), (0, 0), (0, 10)), 90.0, places=3)

    def test_degenerate_point_returns_none(self):
        self.assertIsNone(angle_3pt((0, 0), (0, 0), (5, 5)))


class KneeAngleTests(unittest.TestCase):
    def test_standing_legs_are_straight(self):
        k, c, b = standing()
        self.assertAlmostEqual(knee_angle(k, c, 0.3), 180.0, delta=1.0)

    def test_seated_legs_are_bent(self):
        k, c, b = seated()
        a = knee_angle(k, c, 0.3)
        self.assertIsNotNone(a)
        self.assertLess(a, 120)

    def test_none_when_legs_not_visible(self):
        k, c, b = standing(hide=(11, 12, 13, 14, 15, 16))
        self.assertIsNone(knee_angle(k, c, 0.3))

    def test_still_works_with_only_one_leg_visible(self):
        k, c, b = standing(hide=(12, 14, 16))     # right hip/knee/ankle hidden
        self.assertAlmostEqual(knee_angle(k, c, 0.3), 180.0, delta=1.0)


class ClassifyFrameTests(unittest.TestCase):
    """classify_frame() is a pure function of (pose dict, config, knee angle) - test it
    directly with hand-built pose dicts rather than real keypoints, as a unit test on top
    of the keypoint-level tests above."""

    def _pose(self, **over):
        p = {'is_fallen': False, 'torso_angle': 90.0}
        p.update(over)
        return p

    def test_fallen_pose_is_lying_whatever_the_knee_angle_says(self):
        self.assertEqual(classify_frame(self._pose(is_fallen=True, torso_angle=10), cfg()['behavior'], 180), LYING)

    def test_upright_straight_legs_is_standing(self):
        self.assertEqual(classify_frame(self._pose(torso_angle=90), cfg()['behavior'], 180), STANDING)

    def test_upright_bent_knees_is_sitting(self):
        self.assertEqual(classify_frame(self._pose(torso_angle=85), cfg()['behavior'], 95), SITTING)

    def test_tilted_torso_straight_legs_is_bending(self):
        self.assertEqual(classify_frame(self._pose(torso_angle=50), cfg()['behavior'], 178), BENDING)

    def test_tilted_torso_wins_over_bent_knees(self):
        # someone crouching down (torso tilted AND knees bent) reads as bending, not sitting
        self.assertEqual(classify_frame(self._pose(torso_angle=45), cfg()['behavior'], 90), BENDING)

    def test_no_knee_data_falls_back_to_standing_when_torso_upright(self):
        self.assertEqual(classify_frame(self._pose(torso_angle=90), cfg()['behavior'], None), STANDING)

    def test_no_knee_or_torso_data_defaults_to_standing(self):
        self.assertEqual(classify_frame(self._pose(torso_angle=None), cfg()['behavior'], None), STANDING)


class BehaviorTrackerTests(unittest.TestCase):
    def _run(self, bt, key, frame_fn, seconds, fps=15, t0=0.0, bcfg=None):
        bcfg = bcfg or cfg()['behavior']
        t = t0
        act = None
        for _ in range(int(seconds * fps)):
            k, c, b = frame_fn()
            pose = analyze_pose(k, c, b, cfg()['detection'])
            act = bt.update(key, k, c, pose, t, bcfg)
            t += 1.0 / fps
        return act, t

    def test_standing_is_reported_as_standing(self):
        bt = BehaviorTracker()
        act, _ = self._run(bt, 'p1', lambda: standing(), 2)
        self.assertEqual(act, STANDING)

    def test_seated_is_reported_as_sitting(self):
        bt = BehaviorTracker()
        act, _ = self._run(bt, 'p1', lambda: seated(), 2)
        self.assertEqual(act, SITTING)

    def test_lying_is_reported_as_lying(self):
        bt = BehaviorTracker()
        act, _ = self._run(bt, 'p1', lambda: standing(tilt_deg=90), 2)
        self.assertEqual(act, LYING)

    def test_moving_fast_enough_is_reported_as_walking(self):
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        t = 0.0
        act = None
        for i in range(60):
            k, c, b = standing(x=320 + i * 15)
            pose = analyze_pose(k, c, b, cfg()['detection'])
            act = bt.update('p1', k, c, pose, t, bcfg)
            t += 1.0 / 15
        self.assertEqual(act, WALKING)

    def test_standing_still_never_reads_as_walking(self):
        bt = BehaviorTracker()
        act, _ = self._run(bt, 'p1', lambda: standing(), 3)
        self.assertEqual(act, STANDING)

    def test_moving_very_fast_is_reported_as_running(self):
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        t = 0.0
        act = None
        for i in range(60):
            k, c, b = standing(x=320 + i * 28)     # much faster than the walking test above
            pose = analyze_pose(k, c, b, cfg()['detection'])
            act = bt.update('p1', k, c, pose, t, bcfg)
            t += 1.0 / 15
        self.assertEqual(act, RUNNING)

    def test_bouncing_in_place_is_reported_as_jumping(self):
        # Rigidly translating the whole standing skeleton up and down keeps its shape -
        # torso angle, knee angle - exactly as upright "standing" throughout, so this
        # isolates the vertical-bounce signal from everything else classify_frame checks.
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        t = 0.0
        act = None
        for _ in range(30):                        # 2 s of quick bouncing, feet otherwise still
            y = 450 - 100 * math.sin(2 * math.pi * 2.5 * t)
            k, c, b = standing(y=y)
            pose = analyze_pose(k, c, b, cfg()['detection'])
            act = bt.update('p1', k, c, pose, t, bcfg)
            t += 1.0 / 15
        self.assertEqual(act, JUMPING)

    def test_assist_hint_is_appended_while_running_too(self):
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        t = 0.0
        act = None
        for i in range(60):
            k, c, b = standing(x=320 + i * 28)
            pose = analyze_pose(k, c, b, cfg()['detection'])
            act = bt.update('p1', k, c, pose, t, bcfg, assist_hint='phone')
            t += 1.0 / 15
        self.assertEqual(act, 'running (phone)')

    def test_a_single_glitch_frame_does_not_flip_the_activity(self):
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        t = 0.0
        for _ in range(30):            # settle into "standing" first
            k, c, b = standing()
            pose = analyze_pose(k, c, b, cfg()['detection'])
            bt.update('p1', k, c, pose, t, bcfg)
            t += 1.0 / 15
        k, c, b = standing(tilt_deg=90)      # one bad ("lying") frame
        pose = analyze_pose(k, c, b, cfg()['detection'])
        act = bt.update('p1', k, c, pose, t, bcfg)
        self.assertEqual(act, STANDING, "one glitch frame must not out-vote a whole window of 'standing'")

    def test_forget_clears_history_for_a_reused_key(self):
        bt = BehaviorTracker()
        self._run(bt, 'p1', lambda: standing(tilt_deg=90), 2)         # p1 ends up "lying"
        self.assertEqual(bt.since('p1') is not None, True)
        bt.forget('p1')
        self.assertIsNone(bt.since('p1'))
        act, _ = self._run(bt, 'p1', lambda: standing(), 2)           # a new person reuses id 'p1'
        self.assertEqual(act, STANDING, "stale history from the previous occupant must not leak in")

    def test_since_updates_only_when_the_activity_actually_changes(self):
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        _, t_after_standing = self._run(bt, 'p1', lambda: standing(), 2, bcfg=bcfg)
        since_standing = bt.since('p1')
        act, t_after_sitting = self._run(bt, 'p1', lambda: seated(), 2, t0=t_after_standing, bcfg=bcfg)
        self.assertEqual(act, SITTING)
        self.assertGreater(bt.since('p1'), since_standing)

    def test_assist_hint_is_appended_only_while_sitting(self):
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        t = 0.0
        act = None
        for _ in range(30):
            k, c, b = seated()
            pose = analyze_pose(k, c, b, cfg()['detection'])
            act = bt.update('p1', k, c, pose, t, bcfg, assist_hint='reading')
            t += 1.0 / 15
        self.assertEqual(act, 'sitting (reading)')

    def test_assist_hint_is_appended_while_standing_too(self):
        # someone can be reading, or on their phone/laptop, while standing at a desk -
        # not just while sitting
        bt = BehaviorTracker()
        act, _ = self._run(bt, 'p1', lambda: standing(), 2)
        bcfg = cfg()['behavior']
        k, c, b = standing()
        pose = analyze_pose(k, c, b, cfg()['detection'])
        act = bt.update('p1', k, c, pose, 10.0, bcfg, assist_hint='laptop')
        self.assertEqual(act, 'standing (laptop)')

    def test_assist_hint_is_appended_while_walking_too(self):
        # texting while walking across the room should say so, not just "walking"
        bt = BehaviorTracker()
        bcfg = cfg()['behavior']
        t = 0.0
        act = None
        for i in range(60):
            k, c, b = standing(x=320 + i * 15)
            pose = analyze_pose(k, c, b, cfg()['detection'])
            act = bt.update('p1', k, c, pose, t, bcfg, assist_hint='phone')
            t += 1.0 / 15
        self.assertEqual(act, 'walking (phone)')

    def test_assist_hint_is_ignored_while_lying(self):
        # lying down is fall-adjacent and left alone, whatever the hint says
        bt = BehaviorTracker()
        act, _ = self._run(bt, 'p1', lambda: standing(tilt_deg=90), 2)
        bcfg = cfg()['behavior']
        k, c, b = standing(tilt_deg=90)
        pose = analyze_pose(k, c, b, cfg()['detection'])
        act = bt.update('p1', k, c, pose, 10.0, bcfg, assist_hint='reading')
        self.assertEqual(act, LYING)


if __name__ == '__main__':
    unittest.main()
