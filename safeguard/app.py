"""SafeGuard v4 - main program.

Flow
  IR sensor (or key I, or Arduino offline) -> camera on
  -> pose model finds everyone -> fall confirmed? (fast drop = quick, slow lie-down = longer)
  -> voice + chirp: "Are you okay?" countdown (raise a hand / OK button / key O)
  -> no answer: buzzer + Telegram photo with buttons, then a video clip of the fall
  -> reminders until someone answers; caregiver can reply /coming or /ok from Telegram
  -> person gets up / confirms: alarm off + "person is OK" message
  -> room empty for idle_timeout: camera off, wait for the IR sensor again
"""
import argparse
import logging
import logging.handlers
import os
import queue
import sys
import threading
import time

import numpy as np

from . import faceid, behavior, behavior_db, object_assist
from .config import load_config, save_zones
from .fall_logic import People, EMERGENCY, GREEN, RED, ORANGE, YELLOW
from .pose import analyze_pose, in_ignore_zone, area_at, zone_points, zone_name, point_in_polygon
from .media import Voice, Beeper, ClipRecorder, EventLog, privacy_filter, SKELETON, FACE_KPTS
from .notify import Telegram, SOS_BUTTONS, HELP_TEXT

log = logging.getLogger('safeguard')
WINDOW = 'SafeGuard - Room Safety Monitor'
VERSION = '4.9'


# ------------------------------------------------------------------ logging
class _RepeatFilter(logging.Filter):
    """Collapses identical log lines (the old log had 7000 copies of one error)."""
    def __init__(self):
        super().__init__()
        self.last, self.count, self.t = None, 0, 0.0

    def filter(self, record):
        msg = record.getMessage()
        if msg == self.last and time.time() - self.t < 60:
            self.count += 1
            return False
        if self.count:
            record.msg = f"{msg}   (previous message repeated {self.count}x)"
            record.args = ()
        self.last, self.count, self.t = msg, 0, time.time()
        return True


def setup_logging(path):
    fmt = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    sh = logging.StreamHandler()
    fh = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding='utf-8')
    for h in (sh, fh):
        h.setFormatter(fmt)
        h.addFilter(_RepeatFilter())
        root.addHandler(h)
    for noisy in ('urllib3', 'ultralytics', 'PIL'):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ------------------------------------------------------------------ drawing
def draw_people(img, dets, people_info, debug):
    """Draws each person's skeleton plus a small text block above them: their name/id and
    fall-safety state (always), then - when behaviour tracking is on and has something to
    say (ui.show_behavior, see app.py's monitor()) - a second line with their current area
    and activity ("Desk - sitting (reading)"), so that's visible live on screen and not
    just in behavior.db / menu 8. A third, technical debug line only appears when
    ui.debug_overlay is on.

    The skeleton is body-only (shoulders down) - no line or dot is drawn on anyone's face.
    Keypoints 0-4 (nose, eyes, ears) are still used internally for the fall/head-angle
    math in pose.py exactly as before; this only changes what gets drawn, not detected."""
    import cv2
    for det, info in zip(dets, people_info):
        k, c = det.kpts, det.conf
        color = info[1] if info else (200, 200, 200)
        for a, b in SKELETON:
            if c[a] > 0.3 and c[b] > 0.3:
                cv2.line(img, (int(k[a][0]), int(k[a][1])), (int(k[b][0]), int(k[b][1])), color, 2)
        for i in range(FACE_KPTS, 17):
            if c[i] > 0.3:
                cv2.circle(img, (int(k[i][0]), int(k[i][1])), 3, (255, 255, 255), -1)
        if not info:
            continue
        label, color, pos, dbg, behavior_line = info
        x, y = max(5, int(pos[0]) - 60), max(40, int(pos[1]) - 30)
        lines = [(label, 0.6, 2)]
        if behavior_line:
            lines.append((behavior_line, 0.5, 1))
        if debug and dbg:
            lines.append((dbg, 0.45, 1))
        sizes = [cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)[0] for text, scale, thick in lines]
        max_w = max(tw for tw, th in sizes)
        total_h = sum(th + 6 for tw, th in sizes)
        cv2.rectangle(img, (x - 3, y - sizes[0][1] - 6), (x + max_w + 3, y - sizes[0][1] - 2 + total_h), (0, 0, 0), -1)
        ty = y
        for (text, scale, thick), (tw, th) in zip(lines, sizes):
            cv2.putText(img, text, (x, ty), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick)
            ty += th + 6


def draw_zones(img, zones):
    import cv2
    h, w = img.shape[:2]
    for z in zones:
        points = zone_points(z)
        pts = np.array([[int(x * w), int(y * h)] for x, y in points], np.int32)
        if len(pts) >= 2:
            cv2.polylines(img, [pts], True, (180, 180, 180), 1)
            name = zone_name(z)
            if name:
                cv2.putText(img, name, tuple(pts[0] + [4, -6]), cv2.FONT_HERSHEY_SIMPLEX,
                            0.5, (180, 180, 180), 1, cv2.LINE_AA)


_window_ok = [True]


def show(img, wait_ms):
    """cv2.imshow + waitKey that never crashes. 'opencv-python-headless' (often pulled
    in by other packages) has no window support; then we keep running without a window
    and you watch through the dashboard instead."""
    import cv2
    if not _window_ok[0]:
        time.sleep(wait_ms / 1000)
        return 255
    try:
        cv2.imshow(WINDOW, img)
        return cv2.waitKey(wait_ms) & 0xFF
    except cv2.error:
        _window_ok[0] = False
        log.error("This OpenCV cannot open windows (headless build). Monitoring continues WITHOUT "
                  "a window - use the dashboard. To get the window back run:\n"
                  "    py -3.11 -m pip uninstall -y opencv-python-headless opencv-python\n"
                  "    py -3.11 -m pip install opencv-python")
        return 255


def hud(img, text, alarm, hazard_text=None):
    """The usual one-line status bar, plus - only when a fire/gas hazard is active - a
    second, bigger red banner with what's wrong and a faster border flash than a plain
    fall alarm gets, so the two are never mistaken for each other at a glance."""
    import cv2
    cv2.rectangle(img, (0, 0), (img.shape[1], 28), (0, 0, 0), -1)
    cv2.putText(img, text, (8, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.5, RED if (alarm or hazard_text) else GREEN, 1)
    if hazard_text:
        cv2.rectangle(img, (0, 28), (img.shape[1], 58), RED, -1)
        cv2.putText(img, hazard_text, (8, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2)
        if int(time.time() * 4) % 2:
            cv2.rectangle(img, (0, 0), (img.shape[1] - 1, img.shape[0] - 1), RED, 14)
    elif alarm and int(time.time() * 2) % 2:
        cv2.rectangle(img, (0, 0), (img.shape[1] - 1, img.shape[0] - 1), RED, 10)


# ------------------------------------------------------------------ app
class SafeGuard:
    def __init__(self, cfg, args):
        self.cfg = cfg
        self.args = args
        self.replay = bool(args.replay)
        self.commands = queue.Queue()
        self.events = EventLog(cfg.paths.events_csv)
        self.voice = Voice(dict(cfg.voice, enabled=cfg.voice.enabled and not self.replay))
        self.beeper = Beeper()
        self.recorder = ClipRecorder(cfg.recording, cfg.paths.incident_dir)
        self.tg = Telegram(dict(cfg.telegram, enabled=cfg.telegram.enabled and (not self.replay or args.notify)))
        self.tg.commands = self.commands                 # Telegram + dashboard share one queue
        self.arduino = None
        if cfg.arduino.enabled and not args.no_arduino and not self.replay:
            from .arduino import ArduinoLink
            self.arduino = ArduinoLink(cfg.arduino)
        self.dashboard = None
        if cfg.dashboard.enabled and not self.replay:
            from .dashboard import Dashboard
            self.dashboard = Dashboard(cfg.dashboard, self.commands)
        self.paused_until = 0.0
        self.mode = 'starting'
        self.last_media = None
        self.test_alarm_until = 0.0
        self.writer = None
        self.clock_now = time.time()
        self.crashed = False
        self.manual_help = False             # long-press on the Arduino button = "I need help"
        self.hazard_fire = False             # fire sensor currently active (see handle_hazard_and_occupancy)
        self.hazard_gas = False              # gas sensor currently active
        self.hazard_fire_test = False        # fire test-drill button held (long press) - no real fire
        self.hazard_gas_test = False         # gas test-drill button held (long press) - no real gas
        self.people_count = 0                # door PIR (+1) / door IR (-1) running total, never below zero
        self.face_id_enabled = bool(cfg.face_id.enabled) and not self.replay
        # Standing/sitting/walking/lying/bending + which named zone (--zones) each person
        # is in, logged to behavior.db - see safeguard/behavior.py. Off during --replay
        # (testing/evaluation) so a test video's numbers never mix into real history.
        self.behavior_enabled = bool(cfg.behavior.enabled) and not self.replay
        self.behavior = behavior.BehaviorTracker()
        self.behavior_db_path = cfg.paths.behavior_db
        if self.behavior_enabled:
            behavior_db.init(self.behavior_db_path)

    def maybe_identify(self, person, frame, box, now):
        """Puts a name to a face - but NOT on every frame. A brand new person is tried
        every face_id.retry_interval seconds until a face is actually seen; once face ID
        has pinned a name (or given up because no registered face is visible this isn't
        reset), it is trusted for face_id.recheck_interval seconds before trying again."""
        if not self.face_id_enabled:
            return
        fcfg = self.cfg.face_id
        due_in = fcfg.recheck_interval if person.name else fcfg.retry_interval
        if now - person.name_checked_at < due_in:
            return
        person.name_checked_at = now
        name = faceid.identify(frame, box, fcfg)
        if name and name != person.name:
            log.info("Person %s identified as %s", person.pid, name)
            if self.behavior_enabled:
                # Whatever behavior.db logged for them so far was under the old (anonymous
                # tracker id, or previous name) key - move the CURRENTLY OPEN episode over
                # so the area-time they've already racked up this visit isn't lost.
                behavior_db.rekey(self.behavior_db_path, person.name or person.pid, name, name, now)
        if name:
            person.name = name

    def track_behavior(self, person, det, pose, frame, box, w, h, zones, now):
        """Standing/sitting/walking/running/jumping/lying/bending, which named zone
        (--zones) they're in, and - for anyone standing, sitting, walking or running (not
        lying, bending or jumping) - a quick look for a book/phone/laptop, all logged to
        behavior.db (safeguard/behavior_db.py). Someone can be on their phone while
        standing at a desk, walking across the room or jogging in place, not just while
        sitting still. Keyed by the pinned face-ID name once known, otherwise the pose
        tracker's own id - maybe_identify() above moves behavior.db's record over the
        moment a name gets pinned, so switching from an anonymous id to a name mid-visit
        doesn't lose the time already logged."""
        bcfg, ocfg = self.cfg.behavior, self.cfg.object_assist
        key = person.name or person.pid
        knee_ang = behavior.knee_angle(det.kpts, det.conf, bcfg['min_kpt_conf'])
        raw = behavior.classify_frame(pose, bcfg, knee_ang)
        assist_hint = None
        if raw in (behavior.STANDING, behavior.SITTING, behavior.WALKING, behavior.RUNNING) and ocfg.enabled:
            # not for someone lying down or bending over - see safeguard/object_assist.py's
            # own docstring on why those are skipped
            assist_hint = object_assist.hint_for(frame, box, now, key, ocfg)
        activity = self.behavior.update(key, det.kpts, det.conf, pose, now, bcfg, assist_hint)
        area_name = area_at(pose['cx'], pose['level_y'], w, h, zones)
        behavior_db.record(self.behavior_db_path, key, person.display, area_name, activity,
                            now, self.cfg.face_id.camera_name)
        # remembered on the person so the on-screen overlay (see monitor()'s "behavior_line")
        # can show it live, the same way person.label shows the fall-safety state
        person.activity, person.area = activity, area_name

    def _close_departed_behavior(self, people, before_keys, now):
        """Called right after people.prune() drops whoever hasn't been seen in a while -
        ends whatever area/activity behavior.db still had open for each of them, and
        drops their rolling pose/throttle history, so a different person who later gets
        the same tracker id doesn't inherit either."""
        for pid, key in before_keys.items():
            if pid not in people.people:
                self.behavior.forget(key)
                object_assist.forget(key)
                behavior_db.close(self.behavior_db_path, key, now)

    # ---------------- helpers ----------------
    @property
    def arduino_ok(self):
        return self.arduino is not None and self.arduino.connected

    def key(self, name):
        return ord(self.cfg.ui[name].lower())

    def save_image(self, img, tag):
        import cv2
        os.makedirs(self.cfg.paths.incident_dir, exist_ok=True)
        path = os.path.join(self.cfg.paths.incident_dir, f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}.jpg")
        cv2.imwrite(path, img)
        return path

    def status(self, people):
        tg = 'off' if not self.tg.enabled else (('no internet' if 'internet' in str(self.tg.last_error)
                                                 else 'error') if self.tg.last_error and
                                                (not self.tg.last_ok or self.tg.last_ok < time.time() - 300)
                                                else 'ok')
        return {'mode': self.mode, 'paused': time.time() < self.paused_until,
                'alarm': bool(people and people.any_emergency) or self.manual_help, 'asking': bool(people and people.any_asking),
                'arduino': 'connected' if self.arduino_ok else ('disabled' if self.arduino is None else 'offline'),
                'telegram': tg, 'people': people.summary() if people else [],
                'hazard': {'fire': self.hazard_fire, 'gas': self.hazard_gas,
                           'fire_test': self.hazard_fire_test, 'gas_test': self.hazard_gas_test},
                'occupancy': self.people_count,
                'events': list(self.events.recent)[:15]}

    # ---------------- commands from Telegram / dashboard ----------------
    def handle_commands(self, people, now):
        while True:
            try:
                cmd, arg, cid, who = self.commands.get_nowait()
            except queue.Empty:
                return
            log.info("Command '%s %s' from %s", cmd, arg, who)
            reply = lambda text, photo=None: cid and self.tg.send(text, photo=photo, chat_id=cid)
            if cmd in ('start', 'help'):
                reply(HELP_TEXT)
            elif cmd in ('status', 'photo'):
                st = self.status(people)
                lines = [f"Mode: {st['mode']}" + (" (alerts PAUSED)" if st['paused'] else ''),
                         f"Arduino: {st['arduino']}"]
                lines += [f"{p['name']}: {p['label']}" for p in st['people']] or ['Nobody in view']
                photo = self.save_image(self.last_media, 'status') if self.last_media is not None else None
                reply('\n'.join(lines) if cmd == 'status' else 'Live photo', photo)
            elif cmd in ('ok', 'resolve'):
                ids = people.confirm_safe_all(now, source=who) if people else []
                cleared = self.clear_help(who)
                self.events.add('RESOLVED_BY', ','.join(map(str, ids)), who)
                self.tg.send(f"✅ {who} marked the situation as resolved. Alarm off.")
                if ids or cleared:            # something was actually active - say so in the room too,
                    self.voice.say(self.cfg.voice.safe)  # not just to the caregiver on Telegram
            elif cmd in ('coming', 'ack'):
                n = people.acknowledge(who) if people else 0
                self.events.add('ACK', '', who)
                self.tg.send(f"🚶 {who} is on the way." + ('' if n else ' (no active alarm right now)'))
                self.voice.say(f"Help is coming. {who} is on the way.")
            elif cmd == 'pause':
                mins = float(arg) if arg.replace('.', '', 1).isdigit() else 30
                self.paused_until = time.time() + mins * 60
                if people:
                    people.confirm_safe_all(now, source='pause')
                self.events.add('PAUSED', '', f"{who} {mins:g} min")
                self.tg.send(f"⏸ Fall alerts paused for {mins:g} minutes by {who}. Send /resume to undo.")
            elif cmd == 'resume':
                self.paused_until = 0.0
                self.events.add('RESUMED', '', who)
                self.tg.send(f"▶️ Fall alerts resumed by {who}.")
            elif cmd == 'test':
                self.test_alarm_until = time.time() + 2
                if self.arduino:
                    self.arduino.send('TEST')
                reply("🔔 Alarm test: the buzzer should sound for 2 seconds.")
            elif cmd in ('opendoor', 'door'):
                if self.arduino_ok:
                    self.arduino.send('REMOTE_ALARM')
                    self.events.add('REMOTE_ALARM', '', who)
                    log.warning("Remote door + alarm triggered by %s via Telegram", who)
                    reply(f"🚪 {who} remotely opened the door and triggered the hazard buzzer "
                          f"+ red LED for a few seconds.")
                else:
                    reply("⚠️ Arduino is not connected right now - could not open the door.")
            else:
                reply("Unknown command.\n\n" + HELP_TEXT)

    # ---------------- person events ----------------
    def handle_event(self, ev, person, media):
        pid = person.pid
        who = person.display                  # pinned name, or plain "Someone" if unidentified
        greet = f"{person.name}, " if person.name else ''
        tag = who.replace(' ', '_') if person.name else f"person{pid}"   # filenames still use the
                                                                           # tracker id, never "Someone"
        stamp = time.strftime('%Y-%m-%d %H:%M:%S')
        if ev == 'IMPACT':
            pass                                  # recorded as part of the FALL event, not on its own
        elif ev == 'FALL':
            self.events.add('FALL', pid, person.debug)
        elif ev == 'ASK':
            self.voice.say(greet + self.cfg.voice.ask)
        elif ev == 'SOS':
            self.voice.say(f"{who} has fallen. " + self.cfg.voice.alert)
            log.critical("%s: no response in %ss -> SOS", who, self.cfg.alert.timeout)
            self.events.add('SOS', pid, person.debug)
            photo = self.save_image(media, f"{tag}_SOS")
            text = (f"🚨 FALL ALERT\n{who} fell and did not respond within {self.cfg.alert.timeout} s.\n"
                    f"Time: {stamp}\nPlease check on them immediately.")
            self.tg.send(text, photo=photo, buttons=SOS_BUTTONS, critical=True)
            if self.cfg.telegram.send_video:
                clip_name = f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}_clip"
                self.recorder.capture(clip_name, self.clock_now, lambda p: p and self.tg.send(
                    f"🎥 Video of the moment ({who})", video=p))
        elif ev == 'REMIND':
            mins = int((self.clock_now - person.alert_at) // 60) if person.alert_at else 0
            photo = self.save_image(media, f"{tag}_reminder")
            self.events.add('REMIND', pid, f"{mins} min")
            self.tg.send(f"⚠️ STILL NO RESPONSE\n{who} has been down for "
                         f"{mins + 1}+ minutes since the alert. Time: {stamp}.\nPlease check on them NOW.",
                         photo=photo, buttons=SOS_BUTTONS, critical=True)
        elif ev in ('RESPONDED', 'RECOVERED'):
            how = 'raised a hand / pressed OK' if ev == 'RESPONDED' else 'got back up'
            log.info("%s is OK now (%s).", who, how)
            self.events.add(ev, pid)
            self.voice.say(greet + self.cfg.voice.safe)
            self.tg.send(f"✅ Good news — {who} is okay! They {how}.\n"
                         f"Time: {stamp}. The alarm was switched off.")
        elif ev == 'SAFE_CONFIRMED':
            self.events.add('SAFE_CONFIRMED', pid)
            self.voice.say(greet + self.cfg.voice.safe)

    def raise_help(self, media):
        if self.manual_help:
            return
        self.manual_help = True
        log.critical("HELP button held - manual SOS")
        self.events.add('HELP_BUTTON')
        self.voice.say("Help has been called. Stay calm, someone is coming.")
        photo = self.save_image(media, 'HELP') if media is not None else None
        self.tg.send(f"🆘 HELP REQUESTED\nThe help button in the room was held down.\n"
                     f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}\nPlease check on them immediately.",
                     photo=photo, buttons=SOS_BUTTONS, critical=True)

    def clear_help(self, who):
        if self.manual_help:
            self.manual_help = False
            self.events.add('HELP_RESOLVED', '', who)
            log.info("Manual help request resolved (%s)", who)
            return True
        return False

    # ---------------- fire/gas hazard + door people-counter ----------------
    def handle_hazard_and_occupancy(self, lines):
        """Reacts to the Arduino's FIRE_TRIGGERED/FIRE_CLEAR, GAS_TRIGGERED/GAS_CLEAR,
        FIRE_SILENCED/GAS_SILENCED (the panel hush buttons), FIRE_TEST_TRIGGERED/
        FIRE_TEST_END/GAS_TEST_TRIGGERED/GAS_TEST_END (the panel test-drill buttons),
        ENTRY_TRIGGERED (PIR, at the door) and EXIT_TRIGGERED (the door's own IR sensor)
        events - see arduino/room_safety_monitor/room_safety_monitor.ino. The buzzer, the
        dedicated red hazard LED and the door itself are already handled locally on the
        board by the time these events arrive; this only does the PC-side half: a Telegram
        message + spoken warning for fire/gas (unless hazard.enabled is False - that never
        touches the physical alarm, only the notification), and the running people count
        for occupancy (unless occupancy.enabled is False, in which case the two sensors are
        ignored here - the door still opens for them regardless, that part isn't gated).
        Called from both wait_for_trigger() and monitor() so a hazard is caught even while
        the camera is off between visits.

        A test drill (hazard_fire_test/hazard_gas_test) is tracked separately from a real
        reading (hazard_fire/hazard_gas) so a manual test run can never be mistaken for, or
        accidentally clear, an actual fire/gas event - the Telegram message for a test is
        also clearly marked "(TEST)" so a remote caregiver is never alarmed for real."""
        hcfg, ocfg = self.cfg.hazard, self.cfg.occupancy
        stamp = time.strftime('%Y-%m-%d %H:%M:%S')
        for line in lines:
            if line == 'FIRE_TRIGGERED':
                self.hazard_fire = True
                log.critical("Fire sensor triggered!")
                self.events.add('FIRE_TRIGGERED')
                if hcfg.enabled:
                    self.voice.say(hcfg.fire_voice)
                    self.tg.send(f"🔥 FIRE ALERT\n{hcfg.fire_message}\nTime: {stamp}\n"
                                 f"{self._occupancy_line()}\n"
                                 f"Please check the room immediately.", critical=True)
            elif line == 'FIRE_CLEAR':
                self.hazard_fire = False
                log.info("Fire sensor cleared")
                self.events.add('FIRE_CLEAR')
            elif line == 'GAS_TRIGGERED':
                self.hazard_gas = True
                log.critical("Gas sensor triggered!")
                self.events.add('GAS_TRIGGERED')
                if hcfg.enabled:
                    self.voice.say(hcfg.gas_voice)
                    self.tg.send(f"☣️ GAS LEAK ALERT\n{hcfg.gas_message}\nTime: {stamp}\n"
                                 f"{self._occupancy_line()}\n"
                                 f"Please check the room immediately.", critical=True)
            elif line == 'GAS_CLEAR':
                self.hazard_gas = False
                log.info("Gas sensor cleared")
                self.events.add('GAS_CLEAR')
            elif line == 'FIRE_SILENCED':
                log.info("Fire alarm silenced at the panel")
                self.events.add('FIRE_SILENCED')
                if hcfg.enabled:
                    self.tg.send(f"🔇 Fire alarm silenced at the panel for a few minutes.\nTime: {stamp}")
            elif line == 'GAS_SILENCED':
                log.info("Gas alarm silenced at the panel")
                self.events.add('GAS_SILENCED')
                if hcfg.enabled:
                    self.tg.send(f"🔇 Gas alarm silenced at the panel for a few minutes.\nTime: {stamp}")
            elif line == 'FIRE_TEST_TRIGGERED':
                self.hazard_fire_test = True
                log.info("Fire alarm test triggered at the panel")
                self.events.add('FIRE_TEST_TRIGGERED')
                if hcfg.enabled:
                    self.voice.say(hcfg.fire_voice)
                    self.tg.send(f"🔥 (TEST) Fire alarm test triggered at the panel. This is only a test.\n"
                                 f"Time: {stamp}")
            elif line == 'FIRE_TEST_END':
                self.hazard_fire_test = False
                self.events.add('FIRE_TEST_END')
            elif line == 'GAS_TEST_TRIGGERED':
                self.hazard_gas_test = True
                log.info("Gas alarm test triggered at the panel")
                self.events.add('GAS_TEST_TRIGGERED')
                if hcfg.enabled:
                    self.voice.say(hcfg.gas_voice)
                    self.tg.send(f"☣️ (TEST) Gas alarm test triggered at the panel. This is only a test.\n"
                                 f"Time: {stamp}")
            elif line == 'GAS_TEST_END':
                self.hazard_gas_test = False
                self.events.add('GAS_TEST_END')
            elif line == 'ENTRY_TRIGGERED' and ocfg.enabled:
                self.people_count += 1
                log.info("Entry sensor - people count now %s", self.people_count)
                self.events.add('ENTRY', '', self.people_count)
            elif line == 'EXIT_TRIGGERED' and ocfg.enabled:
                self.people_count = max(0, self.people_count - 1)
                log.info("Exit sensor - people count now %s", self.people_count)
                self.events.add('EXIT', '', self.people_count)

    def _occupancy_line(self):
        """One extra line for a real fire/gas Telegram alert: whether the door's people
        counter currently shows anyone still in the room. This is the same running count
        kept by ENTRY_TRIGGERED/EXIT_TRIGGERED above (door PIR +1 / exit IR -1), which the
        README already calls "not a verified headcount" - an occasional missed trigger can
        make it drift - so this is phrased as a hint for the caregiver to act on, never a
        guarantee that evacuation is confirmed one way or the other. Never added to a hush
        or test-drill message (see handle_hazard_and_occupancy above) - a drill must never
        look like a real headcount."""
        if not self.cfg.occupancy.enabled:
            return "Occupancy counter is off - evacuation status unknown."
        if self.people_count <= 0:
            return "Door counter shows nobody currently in the room (not a verified headcount)."
        who = 'person' if self.people_count == 1 else 'people'
        return (f"⚠️ Door counter shows {self.people_count} {who} still in the room - "
                f"evacuation NOT confirmed.")

    def _hazard_text(self):
        """One line for the HUD/dashboard: a real fire/gas reading always wins the label
        over a test drill (so a real event is never shown as "just a test"), but either
        one shows a hazard banner."""
        parts = []
        if self.hazard_fire:
            parts.append('FIRE DETECTED')
        elif self.hazard_fire_test:
            parts.append('(TEST) FIRE')
        if self.hazard_gas:
            parts.append('GAS LEAK DETECTED')
        elif self.hazard_gas_test:
            parts.append('(TEST) GAS LEAK')
        return ' + '.join(parts) or None

    # ---------------- waiting for the IR sensor ----------------
    def wait_for_trigger(self):
        import cv2
        self.mode = 'waiting'
        if self.arduino is None or self.cfg.camera.always_on:
            return True                                      # no Arduino / always on: watch continuously
        self.arduino.set_monitoring(False)
        self.arduino.lines()
        log.info("Waiting for IR trigger (or press %s)...", self.cfg.ui.key_ir.upper())
        offline_since = None
        screen = np.zeros((230, 640, 3), np.uint8)
        while True:
            if self.cfg.ui.show_window and not self.args.headless:
                img = screen.copy()
                state = 'connected' if self.arduino_ok else 'OFFLINE'
                cv2.putText(img, "Camera off - waiting for the IR sensor", (15, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.7, GREEN, 2)
                cv2.putText(img, f"Arduino: {state}", (15, 90), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                            GREEN if self.arduino_ok else ORANGE, 1)
                if self.cfg.occupancy.enabled:
                    cv2.putText(img, f"People in room: {self.people_count}", (15, 120),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.55, GREEN, 1)
                # fire/gas can happen even with the camera off between visits - this is
                # the only screen shown then, so it needs to say so too, not just monitor()
                haz_txt = self._hazard_text()
                if haz_txt:
                    cv2.putText(img, haz_txt, (15, 155), cv2.FONT_HERSHEY_SIMPLEX, 0.65, RED, 2)
                cv2.putText(img, f"{self.cfg.ui.key_ir.upper()} = start camera   {self.cfg.ui.key_quit.upper()} = quit",
                            (15, 200), cv2.FONT_HERSHEY_SIMPLEX, 0.6, GREEN, 1)
                key = show(img, 50)
            else:
                time.sleep(0.05)
                key = 255
            if key == self.key('key_quit'):
                return False
            if key == self.key('key_ir'):
                log.info("Start key pressed")
                return True
            lines = self.arduino.lines()
            self.handle_hazard_and_occupancy(lines)
            if 'HELP_BUTTON' in lines:
                self.raise_help(None)
                return True
            if 'IR_TRIGGERED' in lines:
                log.info("IR sensor detected someone - starting camera")
                self.events.add('IR_TRIGGER')
                return True
            self.handle_commands(None, time.time())
            if self.dashboard:
                self.dashboard.status = self.status(None)
            # Fail-safe: with a dead Arduino the IR trigger can never come -> watch anyway
            if not self.arduino_ok:
                offline_since = offline_since or time.time()
                if time.time() - offline_since > 15:
                    log.warning("Arduino offline - monitoring continuously so nobody is missed")
                    return True
            else:
                offline_since = None

    # ---------------- the camera loop ----------------
    def monitor(self, detector):
        import cv2
        from .camera import LiveCamera, FileCamera
        cfg = self.cfg
        source = self.args.source if self.args.source is not None else cfg.camera.source
        cam = FileCamera(source) if self.replay else LiveCamera(dict(cfg.camera, source=source))
        people = People(cfg)
        detector.reset()
        self.mode = 'monitoring'
        if self.arduino:
            self.arduino.set_monitoring(True)
        zones = cfg.detection.ignore_zones
        seq, fps, last_t = 0, 0.0, None
        last_person_seen = None
        try:
            while True:
                frame, seq, now = cam.read(seq)
                self.clock_now = now
                if frame is None:
                    if self.replay and seq == -1:
                        return 'end'
                    if not cam.ok:
                        continue
                    continue
                if last_person_seen is None:
                    last_person_seen = now
                if cfg.camera.mirror and not self.replay:
                    frame = cv2.flip(frame, 1)
                h, w = frame.shape[:2]
                if last_t is not None:
                    fps = 0.9 * fps + 0.1 / max(now - last_t, 1e-3) if fps else 1.0 / max(now - last_t, 1e-3)
                last_t = now

                if self.face_id_enabled:
                    # the other project's own "who's in the room" tracking, fed from this
                    # same frame - throttles itself internally, see faceid.track_presence()
                    faceid.track_presence(frame, now, cfg.face_id)

                dets = detector.detect(frame, now)
                min_area = cfg.model.min_box_frac * w * h
                ids = [d.track_id for d in dets]
                if any(i is None for i in ids):
                    auto = people.assign_ids([d.box for d in dets], now)
                    ids = [i if i is not None else a for i, a in zip(ids, auto)]

                paused = time.time() < self.paused_until
                frame_events, infos, seen = [], [], set()
                for det, pid in zip(dets, ids):
                    box = det.box
                    area = (box[2] - box[0]) * (box[3] - box[1])
                    known = pid in people.people and people.people[pid].state != 'NORMAL'
                    if not known and (det.score < cfg.model.min_person_conf or area < min_area):
                        infos.append(None)
                        continue
                    pose = analyze_pose(det.kpts, det.conf, box, cfg.detection)
                    if pose is None:
                        infos.append(None)
                        continue
                    center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
                    person = people.get_or_create(pid, center, pose['size'], now)
                    person.center, person.size = center, pose['size']
                    seen.add(person.pid)
                    last_person_seen = now
                    if not paused:
                        self.maybe_identify(person, frame, box, now)
                    zone = in_ignore_zone(pose['cx'], pose['level_y'], w, h, zones)
                    if self.behavior_enabled:
                        self.track_behavior(person, det, pose, frame, box, w, h, zones, now)
                    if paused:
                        person.last_seen = now
                        person.label, person.color = 'Alerts paused', YELLOW
                    else:
                        for ev in person.update(pose, now, cfg, in_zone=zone):
                            frame_events.append((ev, person))
                    tag = f"#{person.pid} {person.name} - {person.label}" if person.name \
                        else f"#{person.pid} {person.label}"
                    # second on-screen line: "Desk - sitting (reading)", so behaviour
                    # tracking is visible live, not just in behavior.db / menu 8
                    behavior_line = f"{person.area} - {person.activity}" \
                        if cfg.ui.show_behavior and person.activity else None
                    infos.append((tag, person.color, pose['label_pos'], person.debug, behavior_line))

                if not paused:
                    frame_events += people.tick_unseen(seen, now)

                # ---- overlay: one copy for the screen, a privacy-filtered one for photos/video
                display = frame.copy()
                draw_zones(display, zones)
                draw_people(display, dets, infos, cfg.ui.debug_overlay)
                if cfg.privacy.blur_faces or cfg.privacy.skeleton_only:
                    media = privacy_filter(frame, [(d.kpts, d.conf) for d in dets], cfg.privacy)
                    draw_people(media, dets, infos, False)
                else:
                    media = display
                self.last_media = media
                self.recorder.add(media, now)

                # ---- inputs: Arduino button, keyboard, Telegram/dashboard
                if self.arduino:
                    ard_lines = self.arduino.lines()
                    for line in ard_lines:
                        if line == 'SAFE_BUTTON':
                            log.info("OK button pressed on the Arduino")
                            for pid in people.confirm_safe_all(now, 'button'):
                                frame_events.append(('RESPONDED', people.get(pid)))
                            if self.clear_help('button'):
                                self.tg.send("✅ UPDATE: the OK button was pressed. Alarm off.")
                            self.voice.say(cfg.voice.safe)
                        elif line == 'HELP_BUTTON':
                            self.raise_help(media)
                    self.handle_hazard_and_occupancy(ard_lines)
                self.handle_commands(people, now)

                for ev, person in frame_events:
                    if person is not None:
                        self.handle_event(ev, person, media)
                if self.behavior_enabled:
                    before_keys = {pid: (p.name or p.pid) for pid, p in people.people.items()}
                people.prune(now)
                if self.behavior_enabled:
                    self._close_departed_behavior(people, before_keys, now)

                # ---- outputs
                alarm = people.any_emergency or self.manual_help or time.time() < self.test_alarm_until
                asking = people.any_asking
                if self.arduino:
                    self.arduino.set_alarm(alarm)
                    self.arduino.set_countdown(asking and not alarm)
                # PC speaker: always without Arduino, and as backup while it is unplugged
                self.beeper.set(alarm and not self.arduino_ok and not self.replay,
                                chirp=asking and not self.arduino_ok and not self.replay)

                ard = 'Arduino OK' if self.arduino_ok else ('no Arduino' if self.arduino is None else 'ARDUINO OFFLINE')
                occ_text = f" | room count {self.people_count}" if cfg.occupancy.enabled else ''
                hazard_text = self._hazard_text()
                hud(display, f"SafeGuard {VERSION} | {ard} | people {len(people.visible(now))}{occ_text} | {fps:.0f} FPS"
                             f"{' | PAUSED' if paused else ''} | alarm {'ON' if alarm else 'off'}"
                             f" | {cfg.ui.key_safe.upper()}=I'm OK {cfg.ui.key_pause.upper()}=pause "
                             f"{cfg.ui.key_quit.upper()}=quit", alarm, hazard_text)
                if self.dashboard:
                    self.dashboard.update_frame(media, time.time())
                    self.dashboard.status = self.status(people)
                if self.args.save_video:
                    if self.writer is None:
                        self.writer = cv2.VideoWriter(self.args.save_video, cv2.VideoWriter_fourcc(*'mp4v'),
                                                      15, (display.shape[1], display.shape[0]))
                    self.writer.write(display)

                key = 255
                if cfg.ui.show_window and not self.args.headless:
                    key = show(display, 1)
                if key == self.key('key_safe'):
                    log.info("Keyboard: I'm OK")
                    for pid in people.confirm_safe_all(now, 'keyboard'):
                        self.handle_event('RESPONDED', people.get(pid), media)
                    if self.clear_help('keyboard'):
                        self.tg.send("✅ UPDATE: help request cancelled at the PC. Alarm off.")
                elif key == self.key('key_pause'):
                    self.commands.put(('resume' if paused else 'pause', '30', None, 'Keyboard'))
                elif key == self.key('key_quit'):
                    return 'quit'

                idle_for = now - last_person_seen
                if (self.arduino_ok and not people.any_emergency and not people.any_asking and not self.manual_help
                        and not cfg.camera.always_on and idle_for > cfg.alert.idle_timeout):
                    log.info("Room empty for %ss - camera off", cfg.alert.idle_timeout)
                    self.events.add('ROOM_EMPTY')
                    return 'idle'
        finally:
            self.beeper.set(False)
            if self.arduino:
                self.arduino.set_alarm(False)
                self.arduino.set_countdown(False)
            cam.release()

    # ---------------- top level ----------------
    def run(self):
        from .detectors import make_detector
        if self.arduino:
            self.arduino.start()
            self.arduino.wait_connected(5)
        self.tg.start()
        if self.dashboard:
            self.dashboard.start()
        detector = make_detector(self.cfg.model)
        if self.cfg.telegram.startup_message and not self.replay:
            self.tg.send(f"🟢 SafeGuard {VERSION} is online and watching.\n"
                         f"Arduino: {'connected' if self.arduino_ok else 'not connected'}\nSend /help for commands.")
        self.events.add('START', '', VERSION)
        self.detector = detector
        reason = 'quit'
        try:
            while True:
                if not self.replay and not self.wait_for_trigger():
                    break
                reason = self.monitor(detector)
                if reason in ('quit', 'end'):
                    break
        except Exception:
            self.crashed = True
            raise
        finally:
            self.mode = 'stopped'
            self.events.add('STOP', '', reason)
            self.recorder.flush()
            detector.close()
            faceid.shutdown()   # closes any open visits, frees the camera lock for monitor.py
            if self.behavior_enabled:
                behavior_db.close_all(self.behavior_db_path, time.time())
            if self.writer is not None:
                self.writer.release()
            if not self.replay and not self.crashed and self.cfg.telegram.startup_message:
                self.tg.send("🔴 SafeGuard was stopped from the PC. The room is NOT being monitored.")
            self.tg.flush(8)
            if not self.crashed:
                self.tg.stop()
            if self.arduino:
                self.arduino.stop()
            if self.dashboard:
                self.dashboard.stop()
            try:
                import cv2
                cv2.destroyAllWindows()
            except Exception:
                pass
        return reason


# ------------------------------------------------------------------ zone editor
def _copy_zone(z):
    """Deep-copies one zone, keeping its shape (named dict or bare point list) as-is."""
    if isinstance(z, dict):
        return {'name': z.get('name'), 'points': [list(p) for p in z.get('points', [])]}
    return [list(p) for p in z]


def _rename_zone(zones, idx, name):
    """Gives (or clears) a zone's name, in place. A blank name turns it back into the
    plain, old-style [[x,y],...] shape, since there's then nothing extra to remember."""
    pts = zone_points(zones[idx])
    zones[idx] = {'name': name, 'points': pts} if name else list(pts)


def edit_zones(cfg, args):
    """Click around the bed / sofa / desk etc to mark areas. Right click finishes a
    shape, which can then be named ("Bed", "Desk", ...) - naming is optional: an unnamed
    zone still works exactly as before (it suppresses falls there), it just counts as
    "General area" for behaviour/presence tracking instead of its own named area. Press
    N any time to rename a zone already on screen (including old ones from before this
    feature existed)."""
    import cv2
    from .camera import _open
    cap = _open(args.source if args.source is not None else cfg.camera.source, cfg.camera.width, cfg.camera.height)
    if cap is None:
        print("Could not open camera")
        return
    zones = [_copy_zone(z) for z in cfg.detection.ignore_zones]
    current = []
    ok, frame = cap.read()
    h, w = frame.shape[:2]

    mode = 'draw'          # 'draw' | 'select_rename' (click a zone to name it) | 'naming' (typing)
    naming_idx = None
    name_buf = ''

    def on_mouse(ev, x, y, *_):
        nonlocal mode, naming_idx, name_buf
        if mode == 'select_rename':
            if ev == cv2.EVENT_LBUTTONDOWN:
                nx, ny = x / w, y / h
                for i, z in enumerate(zones):
                    pts = zone_points(z)
                    if len(pts) >= 3 and point_in_polygon(nx, ny, pts):
                        naming_idx, name_buf, mode = i, (zone_name(z) or ''), 'naming'
                        return
                mode = 'draw'   # clicked outside every zone - give up on renaming
            return
        if ev == cv2.EVENT_LBUTTONDOWN:
            current.append([round(x / w, 4), round(y / h, 4)])
        elif ev == cv2.EVENT_RBUTTONDOWN and len(current) >= 3:
            zones.append(current.copy())
            naming_idx, name_buf, mode = len(zones) - 1, '', 'naming'
            current.clear()

    cv2.namedWindow('Zones')
    cv2.setMouseCallback('Zones', on_mouse)
    while True:
        ok, f = cap.read()
        if ok:
            frame = cv2.flip(f, 1) if cfg.camera.mirror else f
        img = frame.copy()
        draw_zones(img, zones)
        for p in current:
            cv2.circle(img, (int(p[0] * w), int(p[1] * h)), 4, (0, 255, 255), -1)
        if len(current) >= 2:
            cv2.polylines(img, [np.array([[int(x * w), int(y * h)] for x, y in current], np.int32)], False, (0, 255, 255), 2)
        if mode == 'naming':
            cv2.putText(img, f"Name this zone, Enter to save (blank = no name), Esc to skip: {name_buf}_",
                        (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        elif mode == 'select_rename':
            cv2.putText(img, "Click inside a zone to name/rename it  (Esc: cancel)",
                        (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        else:
            cv2.putText(img, "Left click: add corner  Right click: finish zone  N: name/rename a zone  "
                              "U: undo  C: clear  S: save  Q: quit",
                        (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 255), 1)
        cv2.imshow('Zones', img)
        k = cv2.waitKey(30) & 0xFF
        if mode == 'naming':
            if k in (13, 10):
                _rename_zone(zones, naming_idx, name_buf.strip())
                name_buf, mode = '', 'draw'
            elif k == 27:
                name_buf, mode = '', 'draw'
            elif k in (8, 127):
                name_buf = name_buf[:-1]
            elif 32 <= k <= 126 and len(name_buf) < 24:
                name_buf += chr(k)
            continue
        if mode == 'select_rename':
            if k == 27:
                mode = 'draw'
            continue
        if k == ord('u'):
            (current.pop() if current else zones.pop() if zones else None)
        elif k == ord('c'):
            zones.clear()
            current.clear()
        elif k == ord('n') and not current:
            mode = 'select_rename'
        elif k == ord('s'):
            save_zones(args.config, zones)
            named = sum(1 for z in zones if zone_name(z))
            print(f"Saved {len(zones)} zone(s) to {args.config} ({named} named)")
        elif k == ord('q'):
            break
    cap.release()
    cv2.destroyAllWindows()


# ------------------------------------------------------------------ main
def parse_args(argv=None):
    p = argparse.ArgumentParser(description='SafeGuard room safety monitor')
    p.add_argument('--config', default='config.json')
    p.add_argument('--source', help='camera index, video file or rtsp url (overrides config)')
    p.add_argument('--replay', action='store_true', help='process a video file offline (testing / evaluation)')
    p.add_argument('--notify', action='store_true', help='in --replay mode, still send Telegram messages')
    p.add_argument('--save-video', help='write the annotated video to this .mp4')
    p.add_argument('--no-arduino', action='store_true')
    p.add_argument('--headless', action='store_true', help='no window (use the dashboard instead)')
    p.add_argument('--backend', choices=['yolo', 'mediapipe'])
    p.add_argument('--model', help='path to the pose model file')
    p.add_argument('--zones', action='store_true', help='draw bed/sofa zones where lying down is normal')
    p.add_argument('--test-telegram', action='store_true', help='send a test message and exit')
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    cfg = load_config(args.config)
    setup_logging(cfg.paths.log_file)
    log.info("SafeGuard %s starting (Python %s)", VERSION, sys.version.split()[0])
    if args.backend:
        cfg['model']['backend'] = args.backend
    if args.model:
        cfg['model']['mediapipe_path' if cfg.model.backend == 'mediapipe' else 'yolo_path'] = args.model
    if args.replay and not args.source:
        sys.exit("--replay needs --source <video file>")

    if args.zones:
        return edit_zones(cfg, args)
    if args.test_telegram:
        tg = Telegram(cfg.telegram).start()
        if not tg.enabled:
            print(f"\nTelegram is not set up. Looked for: {os.path.abspath(args.config)}"
                  f" ({'found' if os.path.exists(args.config) else 'NOT FOUND'})\n"
                  "It needs \"token\" and \"chat_ids\" in the \"telegram\" section.")
            return
        tg.send("✅ SafeGuard test message - alerts will arrive here.")
        tg.flush(20)
        time.sleep(1)
        print("Sent." if tg.last_ok else f"FAILED: {tg.last_error}")
        return

    # Supervisor: if something unexpected crashes, tell the caregiver and restart.
    crashes = []
    while True:
        app = SafeGuard(cfg, args)
        try:
            app.run()
            return
        except KeyboardInterrupt:
            return
        except Exception as e:
            log.exception("SafeGuard crashed")
            crashes = [t for t in crashes if time.time() - t < 600] + [time.time()]
            app.tg.send(f"⚠️ SafeGuard crashed: {e!r}. " +
                        ("Restarting automatically..." if len(crashes) < 5 else
                         "It crashed 5 times in 10 minutes and has STOPPED. Please check the PC."))
            app.tg.flush(10)
            app.tg.stop()
            if len(crashes) >= 5 or args.replay:
                raise
            time.sleep(5)


if __name__ == '__main__':
    main()
