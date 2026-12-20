"""Tests for how safeguard/app.py wires behavior tracking into SafeGuard itself:
SafeGuard.track_behavior() (per-frame, per-person logging to behavior.db) and the
maybe_identify() hook that moves an open episode from an anonymous tracker id to a
pinned name. Builds a SafeGuard instance the same way test_faceid.py's
MaybeIdentifyTimingTests does (skip __init__ - no camera, Arduino, Telegram etc needed).

Run:  python -m unittest discover tests -v
"""
import copy
import math
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock as mock

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))

from safeguard.config import DEFAULTS, _wrap           # noqa: E402
from safeguard.fall_logic import People, Person        # noqa: E402
from safeguard.pose import analyze_pose                # noqa: E402
from safeguard import behavior, behavior_db, faceid, object_assist   # noqa: E402
from safeguard import app as sg_app                    # noqa: E402

UPRIGHT = {
    0: (0, -0.93), 1: (-0.02, -0.95), 2: (0.02, -0.95), 3: (-0.05, -0.94), 4: (0.05, -0.94),
    5: (-0.12, -0.80), 6: (0.12, -0.80), 7: (-0.15, -0.65), 8: (0.15, -0.65),
    9: (-0.16, -0.50), 10: (0.16, -0.50), 11: (-0.08, -0.50), 12: (0.08, -0.50),
    13: (-0.08, -0.27), 14: (0.08, -0.27), 15: (-0.08, 0.0), 16: (0.08, 0.0)}


def standing(x=320, y=450, h=350, conf=0.9):
    k = np.zeros((17, 2), np.float32)
    for i, (px, py) in UPRIGHT.items():
        k[i] = (x + px * h, y + py * h)
    c = np.full(17, conf, np.float32)
    box = np.array([k[:, 0].min(), k[:, 1].min(), k[:, 0].max(), k[:, 1].max()])
    return k, c, box


class _Det:
    """Just enough of detectors.Detection for track_behavior() - it only reads .kpts/.conf."""
    def __init__(self, kpts, conf):
        self.kpts, self.conf = kpts, conf


def _cfg():
    c = _wrap(copy.deepcopy(DEFAULTS))
    c.object_assist.enabled = False      # keep these tests to the pose/db wiring itself
    return c


class BehaviorWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp, 'behavior.db')
        behavior_db.init(self.db_path)
        self.app = sg_app.SafeGuard.__new__(sg_app.SafeGuard)
        self.app.cfg = _cfg()
        self.app.face_id_enabled = False
        self.app.behavior_enabled = True
        self.app.behavior = behavior.BehaviorTracker()
        self.app.behavior_db_path = self.db_path

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_track_behavior_logs_a_standing_person_under_their_tracker_id(self):
        p = Person(1004, 100.0)
        k, c, box = standing()
        pose = analyze_pose(k, c, box, self.app.cfg.detection)
        self.app.track_behavior(p, _Det(k, c), pose, np.zeros((480, 640, 3), np.uint8), box,
                                640, 480, [], 100.0)
        self.assertEqual(behavior_db.current_area(self.db_path, 1004), ('General area', 'standing', 100.0))

    def test_track_behavior_remembers_activity_and_area_on_the_person_for_the_overlay(self):
        # app.py's monitor() reads person.activity/person.area straight back to build the
        # on-screen "Desk - sitting (reading)" line - see draw_people()
        p = Person(1004, 100.0)
        k, c, box = standing()
        pose = analyze_pose(k, c, box, self.app.cfg.detection)
        self.assertIsNone(p.activity)
        self.assertIsNone(p.area)
        self.app.track_behavior(p, _Det(k, c), pose, np.zeros((480, 640, 3), np.uint8), box,
                                640, 480, [], 100.0)
        self.assertEqual(p.activity, 'standing')
        self.assertEqual(p.area, 'General area')

    def test_track_behavior_logs_under_the_pinned_name_once_one_is_set(self):
        p = Person(1004, 100.0)
        p.name = 'Peter'
        k, c, box = standing()
        pose = analyze_pose(k, c, box, self.app.cfg.detection)
        self.app.track_behavior(p, _Det(k, c), pose, np.zeros((480, 640, 3), np.uint8), box,
                                640, 480, [], 100.0)
        self.assertEqual(behavior_db.current_area(self.db_path, 'Peter'), ('General area', 'standing', 100.0))
        self.assertIsNone(behavior_db.current_area(self.db_path, 1004))

    def test_track_behavior_resolves_a_named_zone(self):
        p = Person(1004, 100.0)
        k, c, box = standing(x=100, y=100, h=50)      # small body, top-left of frame
        pose = analyze_pose(k, c, box, self.app.cfg.detection)
        desk_zone = {'name': 'Desk', 'points': [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]]}
        self.app.track_behavior(p, _Det(k, c), pose, np.zeros((480, 640, 3), np.uint8), box,
                                640, 480, [desk_zone], 100.0)
        area, activity, _ = behavior_db.current_area(self.db_path, 1004)
        self.assertEqual(area, 'Desk')

    def test_maybe_identify_rekeys_the_open_episode_to_the_new_name(self):
        self.app.face_id_enabled = True
        self.app.cfg.face_id.retry_interval = 3
        self.app.cfg.face_id.recheck_interval = 600
        p = Person(1004, 100.0)
        k, c, box = standing()
        pose = analyze_pose(k, c, box, self.app.cfg.detection)
        frame = np.zeros((480, 640, 3), np.uint8)
        self.app.track_behavior(p, _Det(k, c), pose, frame, box, 640, 480, [], 100.0)
        self.assertIsNotNone(behavior_db.current_area(self.db_path, 1004))

        with mock.patch.object(faceid, 'identify', return_value='Peter'):
            self.app.maybe_identify(p, frame, box, 105.0)

        self.assertEqual(p.name, 'Peter')
        self.assertIsNone(behavior_db.current_area(self.db_path, 1004),
                          "the old anonymous-id episode must have moved, not stayed open")
        area, activity, since = behavior_db.current_area(self.db_path, 'Peter')
        self.assertEqual(area, 'General area')
        self.assertEqual(since, 100.0, "rekey must keep the ORIGINAL start time, not reset it")

    def test_track_behavior_asks_object_assist_while_standing_not_just_sitting(self):
        self.app.cfg.object_assist.enabled = True
        p = Person(1004, 100.0)
        k, c, box = standing()
        pose = analyze_pose(k, c, box, self.app.cfg.detection)
        with mock.patch.object(object_assist, 'hint_for', return_value='laptop') as m:
            self.app.track_behavior(p, _Det(k, c), pose, np.zeros((480, 640, 3), np.uint8),
                                    box, 640, 480, [], 100.0)
        m.assert_called_once()
        self.assertEqual(behavior_db.current_area(self.db_path, 1004),
                          ('General area', 'standing (laptop)', 100.0))

    def test_track_behavior_asks_object_assist_while_walking(self):
        self.app.cfg.object_assist.enabled = True
        p = Person(1004, 100.0)
        frame = np.zeros((480, 640, 3), np.uint8)
        t = 100.0
        with mock.patch.object(object_assist, 'hint_for', return_value='phone'):
            for i in range(60):
                k, c, box = standing(x=320 + i * 15)
                pose = analyze_pose(k, c, box, self.app.cfg.detection)
                self.app.track_behavior(p, _Det(k, c), pose, frame, box, 640, 480, [], t)
                t += 1.0 / 15
        area, activity, _ = behavior_db.current_area(self.db_path, 1004)
        self.assertEqual(activity, 'walking (phone)')

    def test_close_departed_behavior_ends_the_open_episode_for_whoever_left(self):
        people = People(self.app.cfg)
        people.get_or_create(1004, (100, 100), 100.0, 0.0)
        behavior_db.record(self.db_path, 1004, 'Someone', 'Desk', 'sitting', 0.0)

        before_keys = {pid: (pp.name or pp.pid) for pid, pp in people.people.items()}
        del people.people[1004]      # simulate prune() having just dropped them

        self.app._close_departed_behavior(people, before_keys, 90.0)

        self.assertIsNone(behavior_db.current_area(self.db_path, 1004))

    def test_close_departed_behavior_leaves_people_still_present_alone(self):
        people = People(self.app.cfg)
        people.get_or_create(1004, (100, 100), 100.0, 0.0)
        behavior_db.record(self.db_path, 1004, 'Someone', 'Desk', 'sitting', 0.0)

        before_keys = {pid: (pp.name or pp.pid) for pid, pp in people.people.items()}
        # nobody removed this time - person 1004 is still in people.people

        self.app._close_departed_behavior(people, before_keys, 90.0)

        self.assertEqual(behavior_db.current_area(self.db_path, 1004), ('Desk', 'sitting', 0.0))

    def test_maybe_identify_without_behavior_enabled_never_touches_behavior_db(self):
        self.app.face_id_enabled = True
        self.app.behavior_enabled = False
        self.app.cfg.face_id.retry_interval = 3
        self.app.cfg.face_id.recheck_interval = 600
        p = Person(1004, 100.0)
        frame = np.zeros((10, 10, 3), np.uint8)
        with mock.patch.object(faceid, 'identify', return_value='Peter'):
            self.app.maybe_identify(p, frame, (0, 0, 5, 5), 100.0)   # must not raise
        self.assertEqual(p.name, 'Peter')


if __name__ == '__main__':
    unittest.main()
