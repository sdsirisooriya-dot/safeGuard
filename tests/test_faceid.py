"""Tests for the face-ID bridge (safeguard/faceid.py) and SafeGuard.maybe_identify's
timing. Uses a throwaway COPY of the real face_recognition_system project (not the
delivered one) with its two model files faked out, so this proves the actual
cross-project loading / database-sharing / threshold logic works - not a stand-in.
"""
import copy
import os
import shutil
import socket
import sys
import tempfile
import unittest
import unittest.mock as mock

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))
FR_SOURCE = os.path.join(HERE, '..', '..', 'face_recognition_system')
# The presence-tracking tests below don't need a real, fully-set-up face_recognition_system
# (they fake the model files and mock cv2 - see _fresh_fr_copy_with_fake_models()), so they
# don't have to be skipped just because FR_SOURCE isn't sitting next to SafeGuard on THIS
# machine. They'll use that real sibling folder when it's there (same as FaceIdBridgeTests
# above); otherwise they fall back to another known copy of the project (override with the
# SAFEGUARD_TEST_FR_TEMPLATE env var if it lives somewhere else).
FR_TEMPLATE = FR_SOURCE if os.path.isdir(FR_SOURCE) else os.environ.get(
    'SAFEGUARD_TEST_FR_TEMPLATE', '/mnt/user-data/outputs/face_recognition_system')

from safeguard.config import DEFAULTS, _wrap               # noqa: E402
from safeguard.fall_logic import Person                    # noqa: E402
from safeguard import faceid                                # noqa: E402
from safeguard import app as sg_app                          # noqa: E402


def _fresh_fr_copy(src=FR_SOURCE):
    """A private copy of face_recognition_system, so _start() loads ITS db.py/config.py/
    engine.py under isolated module names and never touches the real faces.db."""
    tmp = tempfile.mkdtemp()
    dst = os.path.join(tmp, 'face_recognition_system')
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns('__pycache__', 'faces.db',
                                                              'snapshots'))
    return dst


def _fresh_fr_copy_with_fake_models():
    """Like _fresh_fr_copy(), but also drops in fake (just big-enough-to-pass-the-size-
    check) model files, so a test that constructs the real analyzer/PresenceEngine never
    tries to hit the network for the real ONNX weights - it mocks the cv2 calls that would
    otherwise parse them. Used for the presence-tracking tests, which construct a full
    PresenceEngine (not just the bridge) and so need this regardless of whether a real
    face_recognition_system with real downloaded models sits next to SafeGuard."""
    dst = _fresh_fr_copy(FR_TEMPLATE)
    models = os.path.join(dst, 'models')
    os.makedirs(models, exist_ok=True)
    for name in ('face_detection_yunet_2023mar.onnx', 'face_recognition_sface_2021dec.onnx'):
        with open(os.path.join(models, name), 'wb') as f:
            f.write(b'\x00' * 60_000)
    return dst


def _clear_bridge_modules():
    try:
        faceid.shutdown()     # closes any presence engine and frees the port lock
    except Exception:
        pass
    faceid._bridge = None
    for m in ('config', 'db', 'engine'):
        sys.modules.pop(m, None)


@unittest.skipUnless(os.path.isdir(FR_SOURCE),
                     "face_recognition_system not found next to SafeGuard - bridge tests skipped")
class FaceIdBridgeTests(unittest.TestCase):
    """Exercises the real loader against a real (copied) face_recognition_system."""

    def setUp(self):
        _clear_bridge_modules()
        self.project_dir = _fresh_fr_copy()

    def tearDown(self):
        _clear_bridge_modules()
        shutil.rmtree(self.project_dir, ignore_errors=True)

    def _fcfg(self):
        return {'enabled': True, 'project_dir': self.project_dir, 'backend': 'opencv',
                'recheck_interval': 600, 'retry_interval': 3, 'min_face_px': 40}

    def test_bridge_loads_and_forces_sface(self):
        br = faceid._start(self._fcfg())
        self.assertIsNotNone(br)
        self.assertEqual(br['config'].BACKEND, 'opencv')
        self.assertEqual(br['analyzer'].model, 'SFace')         # LiteFaceAnalyzer, no TensorFlow
        self.assertIsInstance(br['analyzer'], sys.modules['engine'].LiteFaceAnalyzer)
        # the loaded db module must resolve faces.db INSIDE the copied project, not
        # wherever SafeGuard happens to be running from
        self.assertEqual(os.path.dirname(str(sys.modules['db'].DB_FILE)),
                         os.path.normpath(self.project_dir))

    def test_missing_project_dir_disables_face_id_without_raising(self):
        fcfg = self._fcfg()
        fcfg['project_dir'] = os.path.join(self.project_dir, 'does_not_exist')
        br = faceid._start(fcfg)
        self.assertFalse(br)

    def test_identify_returns_name_only_for_a_named_registered_person(self):
        br = faceid._start(self._fcfg())
        fr_db, fr_engine = sys.modules['db'], sys.modules['engine']
        fr_db.init()
        peter_id, _ = fr_db.create_person('Peter')
        stranger_id, _ = fr_db.create_person(None, auto=True)   # auto-coded, name == code
        close_to_peter = np.zeros(128, np.float32); close_to_peter[0] = 1.0
        close_to_stranger = np.zeros(128, np.float32); close_to_stranger[1] = 1.0
        fr_db.add_encoding(peter_id, close_to_peter, 'registration', 'SFace')
        fr_db.add_encoding(stranger_id, close_to_stranger, 'registration', 'SFace')
        br['gallery'].reload()
        faceid._bridge = br

        fake_face = fr_engine.Face(emb=close_to_peter, box=(0, 0, 50, 50), score=0.99)
        with mock.patch.object(br['analyzer'], 'analyze', return_value=[fake_face]):
            name = faceid.identify(np.zeros((100, 100, 3), np.uint8), (0, 0, 50, 50), self._fcfg())
        self.assertEqual(name, 'Peter')

        fake_face2 = fr_engine.Face(emb=close_to_stranger, box=(0, 0, 50, 50), score=0.99)
        with mock.patch.object(br['analyzer'], 'analyze', return_value=[fake_face2]):
            name2 = faceid.identify(np.zeros((100, 100, 3), np.uint8), (0, 0, 50, 50), self._fcfg())
        self.assertIsNone(name2, "an auto-coded (un-named) person must never be spoken as a name")

    def test_identify_returns_none_with_no_bridge(self):
        # project_dir wrong -> bridge disabled -> identify() must stay silent, never raise
        fcfg = self._fcfg()
        fcfg['project_dir'] = '/nonexistent/path'
        self.assertIsNone(faceid.identify(np.zeros((10, 10, 3), np.uint8), (0, 0, 5, 5), fcfg))


@unittest.skipUnless(os.path.isdir(FR_TEMPLATE),
                     "no face_recognition_system template found - presence tests skipped")
class PresenceTrackingTests(unittest.TestCase):
    """track_presence() is what lets face_recognition_system's OWN "who's in the room"
    tracking run from SafeGuard's camera, instead of needing monitor.py started as a
    second process that would fight SafeGuard for the one physical camera. Uses fake
    model files + mocked cv2 (unlike FaceIdBridgeTests above) because constructing a full
    PresenceEngine shouldn't depend on real downloaded ONNX weights being present."""

    def setUp(self):
        _clear_bridge_modules()
        self.project_dir = _fresh_fr_copy_with_fake_models()

    def tearDown(self):
        _clear_bridge_modules()
        shutil.rmtree(self.project_dir, ignore_errors=True)

    def _fcfg(self, **over):
        fcfg = {'enabled': True, 'project_dir': self.project_dir, 'backend': 'opencv',
                'recheck_interval': 600, 'retry_interval': 3, 'min_face_px': 40,
                'track_presence': True, 'camera_name': None}
        fcfg.update(over)
        return fcfg

    def _start(self, **over):
        with mock.patch('cv2.FaceDetectorYN_create', return_value=mock.Mock()), \
             mock.patch('cv2.FaceRecognizerSF_create', return_value=mock.Mock()):
            return faceid._start(self._fcfg(**over))

    def test_presence_tracking_starts_by_default(self):
        br = self._start()
        self.assertIsNotNone(br)
        self.assertIsNotNone(br['presence'], "face_id.track_presence defaults to on")

    def test_track_presence_is_a_noop_when_face_id_is_unavailable(self):
        fcfg = self._fcfg()
        fcfg['project_dir'] = '/nonexistent/path'
        faceid.track_presence(np.zeros((10, 10, 3), np.uint8), 100.0, fcfg)   # must not raise

    def test_track_presence_is_throttled_to_the_other_projects_process_fps(self):
        br = self._start()
        faceid._bridge = br
        frame = np.zeros((10, 10, 3), np.uint8)
        # the copied project's config.py has PROCESS_FPS = 4 -> one real scan every 0.25s
        with mock.patch.object(br['presence'], 'process') as proc, \
             mock.patch.object(br['presence'].presence, 'tick') as tick:
            faceid.track_presence(frame, 100.00, self._fcfg())   # first ever call -> scans
            faceid.track_presence(frame, 100.10, self._fcfg())   # too soon -> just ticks
            faceid.track_presence(frame, 100.30, self._fcfg())   # 0.25s passed -> scans again
        self.assertEqual(proc.call_count, 2)
        tick.assert_called_once()

    def test_a_second_copy_leaves_presence_tracking_to_whoever_has_the_camera(self):
        # Simulate face_recognition_system's own monitor.py (or a second SafeGuard)
        # already running, by holding the exact same local-port lock it uses.
        guard = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        guard.bind(('127.0.0.1', faceid._PRESENCE_LOCK_PORT))
        try:
            br = self._start()
            self.assertIsNotNone(br, "face ID for fall alerts must still work")
            self.assertIsNone(br['presence'], "presence tracking must be left to whoever "
                                               "already holds the camera")
        finally:
            guard.close()

    def test_shutdown_frees_the_port_for_a_later_monitor_py(self):
        br = self._start()
        faceid._bridge = br
        faceid.shutdown()
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(('127.0.0.1', faceid._PRESENCE_LOCK_PORT))   # only works if freed
        finally:
            probe.close()


def _cfg():
    c = copy.deepcopy(DEFAULTS)
    return _wrap(c)


class MaybeIdentifyTimingTests(unittest.TestCase):
    """face_id.recheck_interval / retry_interval must actually gate how often
    faceid.identify() is called - this is the "no need to run it every time" behaviour."""

    def setUp(self):
        self.app = sg_app.SafeGuard.__new__(sg_app.SafeGuard)   # skip __init__ (no camera etc.)
        self.app.cfg = _cfg()
        self.app.cfg.face_id.retry_interval = 3
        self.app.cfg.face_id.recheck_interval = 600
        self.app.face_id_enabled = True
        self.app.behavior_enabled = False   # not what these timing tests are about
        self.frame = np.zeros((10, 10, 3), np.uint8)
        self.box = (0, 0, 5, 5)

    def test_first_attempt_happens_immediately(self):
        p = Person(1, 100.0)
        with mock.patch.object(faceid, 'identify', return_value=None) as m:
            self.app.maybe_identify(p, self.frame, self.box, 100.0)
        m.assert_called_once()

    def test_unidentified_person_is_retried_on_retry_interval_not_every_frame(self):
        p = Person(1, 100.0)
        with mock.patch.object(faceid, 'identify', return_value=None) as m:
            self.app.maybe_identify(p, self.frame, self.box, 100.0)   # attempt #1
            self.app.maybe_identify(p, self.frame, self.box, 101.0)   # too soon
            self.app.maybe_identify(p, self.frame, self.box, 102.9)   # still too soon
            self.app.maybe_identify(p, self.frame, self.box, 103.1)   # retry_interval (3s) passed
        self.assertEqual(m.call_count, 2)

    def test_once_named_it_is_pinned_for_recheck_interval_not_retry_interval(self):
        p = Person(1, 100.0)
        with mock.patch.object(faceid, 'identify', return_value='Peter') as m:
            self.app.maybe_identify(p, self.frame, self.box, 100.0)   # matches -> pinned
        self.assertEqual(p.name, 'Peter')
        with mock.patch.object(faceid, 'identify', return_value='Peter') as m2:
            self.app.maybe_identify(p, self.frame, self.box, 103.1)   # only +3.1s: must NOT re-check
            self.app.maybe_identify(p, self.frame, self.box, 200.0)   # still well under 600s
        m2.assert_not_called()
        with mock.patch.object(faceid, 'identify', return_value='Peter') as m3:
            self.app.maybe_identify(p, self.frame, self.box, 701.0)   # 601s later -> re-check
        m3.assert_called_once()

    def test_face_id_disabled_never_calls_identify(self):
        self.app.face_id_enabled = False
        p = Person(1, 100.0)
        with mock.patch.object(faceid, 'identify') as m:
            self.app.maybe_identify(p, self.frame, self.box, 100.0)
        m.assert_not_called()


class PersonDisplayTests(unittest.TestCase):
    def test_falls_back_to_someone(self):
        # a bare tracker-id number means nothing to whoever reads/hears the alert
        self.assertEqual(Person(1234, 0.0).display, 'Someone')

    def test_uses_the_pinned_name_once_set(self):
        p = Person(1234, 0.0)
        p.name = 'Peter'
        self.assertEqual(p.display, 'Peter')


if __name__ == '__main__':
    unittest.main()
