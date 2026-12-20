"""Tests for safeguard/app.py's handle_commands() - the Telegram (and dashboard) caregiver
commands: /ok /resolve (and that they speak the "glad you are okay" voice line in the room,
not just message the caregiver back - see CHANGELOG), and the new /opendoor remote door +
hazard-buzzer trigger (safeguard/arduino.py's REMOTE_ALARM,
arduino/room_safety_monitor/room_safety_monitor.ino). Built the same way
test_hazard_occupancy.py does (SafeGuard.__new__ - no camera/real Arduino/Telegram needed).

Run:  python -m unittest discover tests -v
"""
import copy
import os
import queue
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))

from safeguard.config import DEFAULTS, _wrap        # noqa: E402
from safeguard.fall_logic import People, EMERGENCY    # noqa: E402
from safeguard import app as sg_app                   # noqa: E402


def _cfg():
    return _wrap(copy.deepcopy(DEFAULTS))


class _FakeTelegram:
    def __init__(self):
        self.sent = []

    def send(self, text, photo=None, video=None, buttons=None, chat_id=None, critical=False):
        self.sent.append({'text': text, 'chat_id': chat_id, 'critical': critical})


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


class _FakeArduino:
    def __init__(self, connected=True):
        self.connected = connected
        self.sent = []

    def send(self, cmd):
        self.sent.append(cmd)


class _CommandTestBase(unittest.TestCase):
    def setUp(self):
        self.app = sg_app.SafeGuard.__new__(sg_app.SafeGuard)
        self.app.cfg = _cfg()
        self.app.events = _FakeEvents()
        self.app.tg = _FakeTelegram()
        self.app.voice = _FakeVoice()
        self.app.commands = queue.Queue()
        self.app.manual_help = False
        self.app.arduino = None
        self.app.last_media = None
        self.app.mode = 'idle'
        self.app.paused_until = 0.0
        self.app.test_alarm_until = 0.0

    def fire(self, cmd, arg='', cid='1', who='Caregiver', people=None, now=0.0):
        self.app.commands.put((cmd, arg, cid, who))
        self.app.handle_commands(people, now)


class OkCommandVoiceTests(_CommandTestBase):
    """/ok (and its /resolve alias) used to only message the caregiver back on Telegram -
    nobody in the room itself heard the "glad you are okay" line, unlike the physical OK
    button or the O key, which both already said it. Now it does too, but only when
    something was actually active (a real person mid-alert, or a manual HELP press) -
    not on every stray /ok with nothing going on."""

    def test_speaks_when_a_tracked_person_was_in_emergency(self):
        people = People(self.app.cfg)
        p = people.get_or_create(1, (0, 0), 100, 0.0)
        p.state = EMERGENCY
        self.fire('ok', people=people, now=1.0)
        self.assertIn(self.app.cfg.voice.safe, self.app.voice.said)

    def test_resolve_alias_also_speaks(self):
        people = People(self.app.cfg)
        p = people.get_or_create(2, (0, 0), 100, 0.0)
        p.state = EMERGENCY
        self.fire('resolve', people=people, now=1.0)
        self.assertIn(self.app.cfg.voice.safe, self.app.voice.said)

    def test_speaks_for_a_manual_help_press_even_with_nobody_tracked(self):
        self.app.manual_help = True
        self.fire('ok', people=None, now=1.0)
        self.assertIn(self.app.cfg.voice.safe, self.app.voice.said)

    def test_does_not_speak_when_nothing_was_active(self):
        self.fire('ok', people=None, now=1.0)
        self.assertEqual(self.app.voice.said, [])

    def test_still_sends_the_caregiver_telegram_update_either_way(self):
        self.fire('ok', people=None, now=1.0)
        self.assertEqual(len(self.app.tg.sent), 1)
        self.assertIn('resolved', self.app.tg.sent[0]['text'].lower())


class OpenDoorCommandTests(_CommandTestBase):
    """/opendoor: a caregiver remotely opens the door and sounds the hazard buzzer + red
    LED for a few seconds (safeguard/arduino.py's REMOTE_ALARM -> room_safety_monitor.ino),
    with no flame/gas sensor involved - see notify.py's HELP_TEXT."""

    def test_sends_remote_alarm_when_arduino_is_connected(self):
        self.app.arduino = _FakeArduino(connected=True)
        self.fire('opendoor')
        self.assertIn('REMOTE_ALARM', self.app.arduino.sent)
        self.assertIn('REMOTE_ALARM', [r[0] for r in self.app.events.rows])
        self.assertEqual(len(self.app.tg.sent), 1)
        self.assertIn('door', self.app.tg.sent[0]['text'].lower())

    def test_door_alias_works_too(self):
        self.app.arduino = _FakeArduino(connected=True)
        self.fire('door')
        self.assertIn('REMOTE_ALARM', self.app.arduino.sent)

    def test_warns_instead_of_crashing_when_arduino_is_not_connected(self):
        self.app.arduino = None
        self.fire('opendoor')
        self.assertEqual(len(self.app.tg.sent), 1)
        self.assertIn('not connected', self.app.tg.sent[0]['text'].lower())
        self.assertEqual([r[0] for r in self.app.events.rows], [])   # nothing to log - nothing happened

    def test_warns_when_arduino_object_exists_but_is_offline(self):
        self.app.arduino = _FakeArduino(connected=False)
        self.fire('opendoor')
        self.assertEqual(self.app.arduino.sent, [])
        self.assertIn('not connected', self.app.tg.sent[0]['text'].lower())


if __name__ == '__main__':
    unittest.main()
