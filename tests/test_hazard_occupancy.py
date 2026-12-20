"""Tests for safeguard/app.py's handle_hazard_and_occupancy() - the PC-side half of the
fire/gas sensor and the door's PIR (entry) / IR (exit) people counter (see
arduino/room_safety_monitor/room_safety_monitor.ino, section 13 / 14 of the README). The
buzzer, the dedicated red hazard LED and the door itself are already handled locally on the
Arduino by the time these events arrive here - this only covers the Telegram message +
spoken warning for fire/gas, and the running people count for occupancy. Built the same way
test_behavior_wiring.py does (SafeGuard.__new__ - no camera/Arduino/Telegram needed).

Run:  python -m unittest discover tests -v
"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))

from safeguard.config import DEFAULTS, _wrap        # noqa: E402
from safeguard import app as sg_app                  # noqa: E402


def _cfg():
    return _wrap(copy.deepcopy(DEFAULTS))


class _FakeTelegram:
    def __init__(self):
        self.sent = []

    def send(self, text, photo=None, video=None, buttons=None, chat_id=None, critical=False):
        self.sent.append({'text': text, 'critical': critical})


class _FakeVoice:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)


class _FakeEvents:
    def __init__(self):
        self.rows = []

    def add(self, event, person='', detail=''):
        self.rows.append((event, person, detail))


class HazardOccupancyTests(unittest.TestCase):
    def setUp(self):
        self.app = sg_app.SafeGuard.__new__(sg_app.SafeGuard)
        self.app.cfg = _cfg()
        self.app.hazard_fire = False
        self.app.hazard_gas = False
        self.app.hazard_fire_test = False
        self.app.hazard_gas_test = False
        self.app.people_count = 0
        self.app.events = _FakeEvents()
        self.app.tg = _FakeTelegram()
        self.app.voice = _FakeVoice()

    # ---------------- fire ----------------
    def test_fire_triggered_sets_flag_logs_and_notifies(self):
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED'])
        self.assertTrue(self.app.hazard_fire)
        self.assertIn('FIRE_TRIGGERED', [r[0] for r in self.app.events.rows])
        self.assertEqual(len(self.app.tg.sent), 1)
        self.assertTrue(self.app.tg.sent[0]['critical'])
        self.assertIn(self.app.cfg.hazard.fire_message, self.app.tg.sent[0]['text'])
        self.assertEqual(self.app.voice.said, [self.app.cfg.hazard.fire_voice])

    def test_fire_clear_resets_flag_without_a_new_notification(self):
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED'])
        sent_before = len(self.app.tg.sent)
        self.app.handle_hazard_and_occupancy(['FIRE_CLEAR'])
        self.assertFalse(self.app.hazard_fire)
        self.assertIn('FIRE_CLEAR', [r[0] for r in self.app.events.rows])
        self.assertEqual(len(self.app.tg.sent), sent_before)   # no extra message just for clearing

    # ---------------- gas (same wiring, independent of fire) ----------------
    def test_gas_triggered_and_cleared(self):
        self.app.handle_hazard_and_occupancy(['GAS_TRIGGERED'])
        self.assertTrue(self.app.hazard_gas)
        self.assertFalse(self.app.hazard_fire)
        self.assertEqual(len(self.app.tg.sent), 1)
        self.assertIn(self.app.cfg.hazard.gas_message, self.app.tg.sent[0]['text'])
        self.app.handle_hazard_and_occupancy(['GAS_CLEAR'])
        self.assertFalse(self.app.hazard_gas)

    def test_fire_and_gas_track_independently(self):
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED', 'GAS_TRIGGERED'])
        self.assertTrue(self.app.hazard_fire)
        self.assertTrue(self.app.hazard_gas)
        self.app.handle_hazard_and_occupancy(['FIRE_CLEAR'])
        self.assertFalse(self.app.hazard_fire)
        self.assertTrue(self.app.hazard_gas)          # gas unaffected by fire clearing

    # ---------------- fire/gas hush buttons (short press at the panel) ----------------
    def test_fire_silenced_logs_and_sends_an_info_message_but_does_not_touch_the_flag(self):
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED'])
        sent_before = len(self.app.tg.sent)
        self.app.handle_hazard_and_occupancy(['FIRE_SILENCED'])
        self.assertTrue(self.app.hazard_fire)                          # still a real, active hazard
        self.assertIn('FIRE_SILENCED', [r[0] for r in self.app.events.rows])
        self.assertEqual(len(self.app.tg.sent), sent_before + 1)
        self.assertFalse(self.app.tg.sent[-1]['critical'])              # informational, not an emergency retry
        self.assertIn('silenced', self.app.tg.sent[-1]['text'].lower())

    def test_gas_silenced_mirrors_fire(self):
        self.app.handle_hazard_and_occupancy(['GAS_TRIGGERED'])
        self.app.handle_hazard_and_occupancy(['GAS_SILENCED'])
        self.assertTrue(self.app.hazard_gas)
        self.assertIn('GAS_SILENCED', [r[0] for r in self.app.events.rows])

    def test_silence_notification_is_gated_by_hazard_enabled_too(self):
        self.app.cfg.hazard.enabled = False
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED', 'FIRE_SILENCED'])
        self.assertEqual(self.app.tg.sent, [])
        self.assertIn('FIRE_SILENCED', [r[0] for r in self.app.events.rows])  # still logged

    # ---------------- fire/gas test-drill buttons (long press at the panel) ----------------
    def test_fire_test_triggered_sets_test_flag_not_the_real_one_and_marks_telegram_as_a_test(self):
        self.app.handle_hazard_and_occupancy(['FIRE_TEST_TRIGGERED'])
        self.assertTrue(self.app.hazard_fire_test)
        self.assertFalse(self.app.hazard_fire)                          # never confused with a real fire
        self.assertEqual(len(self.app.tg.sent), 1)
        self.assertIn('(TEST)', self.app.tg.sent[0]['text'])
        self.assertFalse(self.app.tg.sent[0]['critical'])
        self.assertEqual(self.app.voice.said, [self.app.cfg.hazard.fire_voice])

    def test_fire_test_end_clears_only_the_test_flag(self):
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED', 'FIRE_TEST_TRIGGERED'])
        self.app.handle_hazard_and_occupancy(['FIRE_TEST_END'])
        self.assertFalse(self.app.hazard_fire_test)
        self.assertTrue(self.app.hazard_fire)          # a real fire that was also active is unaffected

    def test_gas_test_triggered_and_end(self):
        self.app.handle_hazard_and_occupancy(['GAS_TEST_TRIGGERED'])
        self.assertTrue(self.app.hazard_gas_test)
        self.assertFalse(self.app.hazard_gas)
        self.assertIn('(TEST)', self.app.tg.sent[0]['text'])
        self.app.handle_hazard_and_occupancy(['GAS_TEST_END'])
        self.assertFalse(self.app.hazard_gas_test)

    def test_test_drill_disabled_by_hazard_enabled_still_tracks_state(self):
        self.app.cfg.hazard.enabled = False
        self.app.handle_hazard_and_occupancy(['FIRE_TEST_TRIGGERED'])
        self.assertTrue(self.app.hazard_fire_test)
        self.assertEqual(self.app.tg.sent, [])
        self.assertEqual(self.app.voice.said, [])

    # ---------------- _hazard_text(): real reading always wins the label over a test ----
    def test_hazard_text_prefers_real_over_test_label(self):
        self.app.handle_hazard_and_occupancy(['FIRE_TEST_TRIGGERED'])
        self.assertEqual(self.app._hazard_text(), '(TEST) FIRE')
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED'])        # a real fire starts too
        self.assertEqual(self.app._hazard_text(), 'FIRE DETECTED')      # no longer shown as a test
        self.app.handle_hazard_and_occupancy(['GAS_TEST_TRIGGERED'])
        self.assertEqual(self.app._hazard_text(), 'FIRE DETECTED + (TEST) GAS LEAK')

    def test_hazard_text_none_when_nothing_active(self):
        self.assertIsNone(self.app._hazard_text())

    # ---------------- hazard.enabled only gates the PC-side notification ----------------
    def test_hazard_disabled_still_tracks_state_but_sends_nothing(self):
        self.app.cfg.hazard.enabled = False
        self.app.handle_hazard_and_occupancy(['FIRE_TRIGGERED'])
        self.assertTrue(self.app.hazard_fire)                         # still tracked, for the on-screen HUD
        self.assertIn('FIRE_TRIGGERED', [r[0] for r in self.app.events.rows])  # still logged
        self.assertEqual(self.app.tg.sent, [])                        # but not notified
        self.assertEqual(self.app.voice.said, [])

    # ---------------- occupancy ----------------
    def test_entry_increments_people_count(self):
        self.app.handle_hazard_and_occupancy(['ENTRY_TRIGGERED'])
        self.assertEqual(self.app.people_count, 1)
        self.app.handle_hazard_and_occupancy(['ENTRY_TRIGGERED', 'ENTRY_TRIGGERED'])
        self.assertEqual(self.app.people_count, 3)

    def test_exit_decrements_but_never_below_zero(self):
        self.app.handle_hazard_and_occupancy(['EXIT_TRIGGERED'])      # nobody was ever counted in
        self.assertEqual(self.app.people_count, 0)
        self.app.handle_hazard_and_occupancy(['ENTRY_TRIGGERED', 'ENTRY_TRIGGERED'])
        self.assertEqual(self.app.people_count, 2)
        self.app.handle_hazard_and_occupancy(['EXIT_TRIGGERED', 'EXIT_TRIGGERED', 'EXIT_TRIGGERED'])
        self.assertEqual(self.app.people_count, 0)                     # clamped, not negative

    def test_occupancy_disabled_ignores_entry_and_exit(self):
        self.app.cfg.occupancy.enabled = False
        self.app.handle_hazard_and_occupancy(['ENTRY_TRIGGERED', 'ENTRY_TRIGGERED'])
        self.assertEqual(self.app.people_count, 0)
        self.assertEqual(self.app.events.rows, [])

    def test_unrelated_lines_are_ignored(self):
        self.app.handle_hazard_and_occupancy(['SAFE_BUTTON', 'IR_TRIGGERED', 'ACK PING'])
        self.assertFalse(self.app.hazard_fire)
        self.assertFalse(self.app.hazard_gas)
        self.assertEqual(self.app.people_count, 0)
        self.assertEqual(self.app.tg.sent, [])


if __name__ == '__main__':
    unittest.main()
