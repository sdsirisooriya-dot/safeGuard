"""Unit tests for safeguard/object_assist.py. The real `ultralytics` package may not be
installed in every environment that runs these tests (it's a fairly heavy, optional
dependency - see the module docstring on what happens when it's missing for real), so a
fake `ultralytics` module is injected into sys.modules rather than assuming it's there;
this proves the detection/filtering/throttling logic, not the real YOLO model.

Run:  python -m unittest discover tests -v
"""
import os
import sys
import types
import unittest
import unittest.mock as mock

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))

from safeguard import object_assist as oa    # noqa: E402

# COCO class ids used by the fake model below - matching real yolov8n.pt's own COCO ids
# closely enough for these tests (object_assist only ever looks at the NAME, never the id).
_NAMES = {0: 'person', 1: 'bicycle', 63: 'laptop', 67: 'cell phone', 73: 'book'}
_NAME_TO_ID = {v: k for k, v in _NAMES.items()}


class _FakeBox:
    def __init__(self, cls_id, conf):
        self.cls = [cls_id]
        self.conf = [conf]


class _FakeResult:
    def __init__(self, boxes):
        self.names = _NAMES
        self.boxes = boxes


def _cfg(**over):
    c = {'enabled': True, 'model_path': 'yolov8n.pt', 'device': 'auto', 'imgsz': 320,
         'conf': 0.40, 'interval': 2.0}
    c.update(over)
    return c


def _frame_and_box():
    return np.zeros((200, 200, 3), np.uint8), (40, 40, 160, 160)


class ObjectAssistTests(unittest.TestCase):
    def setUp(self):
        oa._model, oa._device, oa._last = None, ('cpu', False), {}

    def tearDown(self):
        oa._model, oa._device, oa._last = None, ('cpu', False), {}

    def _patched(self, detections):
        """Injects a fake ultralytics module whose YOLO(...) returns a fake model that
        reports exactly `detections` (a list of (class_name, confidence)) for any crop."""
        boxes = [_FakeBox(_NAME_TO_ID[name], conf) for name, conf in detections]
        fake_model = mock.Mock()
        fake_model.predict.return_value = [_FakeResult(boxes)]
        fake_ultralytics = types.ModuleType('ultralytics')
        fake_ultralytics.YOLO = mock.Mock(return_value=fake_model)
        return mock.patch.dict(sys.modules, {'ultralytics': fake_ultralytics}), fake_model, fake_ultralytics

    def test_disabled_never_touches_the_model(self):
        patch_ctx, fake_model, fake_ultralytics = self._patched([('book', 0.9)])
        with patch_ctx:
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg(enabled=False))
        self.assertIsNone(hint)
        fake_ultralytics.YOLO.assert_not_called()

    def test_book_is_reported_as_reading(self):
        patch_ctx, fake_model, _ = self._patched([('book', 0.9)])
        with patch_ctx:
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg())
        self.assertEqual(hint, 'reading')

    def test_phone_is_reported_as_phone(self):
        patch_ctx, fake_model, _ = self._patched([('cell phone', 0.8)])
        with patch_ctx:
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg())
        self.assertEqual(hint, 'phone')

    def test_laptop_is_reported_as_laptop(self):
        patch_ctx, fake_model, _ = self._patched([('laptop', 0.95)])
        with patch_ctx:
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg())
        self.assertEqual(hint, 'laptop')

    def test_uninteresting_objects_give_no_hint(self):
        patch_ctx, fake_model, _ = self._patched([('bicycle', 0.9), ('person', 0.99)])
        with patch_ctx:
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg())
        self.assertIsNone(hint)

    def test_highest_confidence_wins_when_several_are_seen(self):
        patch_ctx, fake_model, _ = self._patched([('book', 0.5), ('cell phone', 0.9)])
        with patch_ctx:
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg())
        self.assertEqual(hint, 'phone')

    def test_throttled_per_person(self):
        patch_ctx, fake_model, _ = self._patched([('book', 0.9)])
        cfg = _cfg(interval=2.0)
        with patch_ctx:
            self.assertEqual(oa.hint_for(*_frame_and_box(), 0.0, 'p1', cfg), 'reading')
            fake_model.predict.reset_mock()
            self.assertIsNone(oa.hint_for(*_frame_and_box(), 0.5, 'p1', cfg))      # too soon
            fake_model.predict.assert_not_called()
            self.assertEqual(oa.hint_for(*_frame_and_box(), 2.1, 'p1', cfg), 'reading')  # enough time passed
            fake_model.predict.assert_called_once()

    def test_each_person_is_throttled_independently(self):
        patch_ctx, fake_model, _ = self._patched([('book', 0.9)])
        cfg = _cfg(interval=2.0)
        with patch_ctx:
            oa.hint_for(*_frame_and_box(), 0.0, 'p1', cfg)
            fake_model.predict.reset_mock()
            oa.hint_for(*_frame_and_box(), 0.1, 'p2', cfg)      # different person - not throttled
            fake_model.predict.assert_called_once()

    def test_forget_clears_the_throttle_for_a_reused_key(self):
        patch_ctx, fake_model, _ = self._patched([('book', 0.9)])
        cfg = _cfg(interval=2.0)
        with patch_ctx:
            oa.hint_for(*_frame_and_box(), 0.0, 'p1', cfg)
            oa.forget('p1')
            fake_model.predict.reset_mock()
            oa.hint_for(*_frame_and_box(), 0.1, 'p1', cfg)      # not throttled - forgotten
            fake_model.predict.assert_called_once()

    def test_model_load_failure_is_silent_and_does_not_keep_retrying(self):
        fake_ultralytics = types.ModuleType('ultralytics')
        fake_ultralytics.YOLO = mock.Mock(side_effect=RuntimeError('no internet'))
        with mock.patch.dict(sys.modules, {'ultralytics': fake_ultralytics}):
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg())
            self.assertIsNone(hint)
            fake_ultralytics.YOLO.reset_mock()
            oa.hint_for(*_frame_and_box(), 10.0, 'p1', _cfg())   # well past the throttle window
            fake_ultralytics.YOLO.assert_not_called()            # cached as "failed" - no retry

    def test_a_detection_error_is_swallowed(self):
        fake_model = mock.Mock()
        fake_model.predict.side_effect = RuntimeError('boom')
        fake_ultralytics = types.ModuleType('ultralytics')
        fake_ultralytics.YOLO = mock.Mock(return_value=fake_model)
        with mock.patch.dict(sys.modules, {'ultralytics': fake_ultralytics}):
            hint = oa.hint_for(*_frame_and_box(), 0.0, 'p1', _cfg())
        self.assertIsNone(hint)

    def test_empty_box_is_a_noop(self):
        patch_ctx, fake_model, _ = self._patched([('book', 0.9)])
        with patch_ctx:
            hint = oa.hint_for(np.zeros((200, 200, 3), np.uint8), (50, 50, 50, 50), 0.0, 'p1', _cfg())
        self.assertIsNone(hint)


if __name__ == '__main__':
    unittest.main()
