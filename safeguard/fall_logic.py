"""Per-person fall state machine + the list of people in the room.

Pure Python, no camera / model / serial, so it can be unit tested with fake poses
and a fake clock (see tests/test_fall_logic.py).

States
  NORMAL      -> body looks fine
  POSSIBLE    -> looks fallen, waiting for confirmation (filters glitches)
  ASKING      -> "Are you okay?" countdown running
  EMERGENCY   -> no answer, SOS sent, alarm on
  SAFE        -> person (or caregiver) confirmed OK; re-checked after safe_hold_time
"""
import collections
import logging
import math

log = logging.getLogger('safeguard')

NORMAL, POSSIBLE, ASKING, EMERGENCY, SAFE = 'NORMAL', 'POSSIBLE', 'ASKING', 'EMERGENCY', 'SAFE'

GREEN, YELLOW, ORANGE, RED, GREY = (0, 200, 0), (0, 220, 255), (0, 140, 255), (0, 0, 255), (160, 160, 160)


class Person:
    def __init__(self, pid, now):
        self.pid = pid
        self.state = NORMAL
        self.last_seen = now
        self.first_seen = now
        self.center = None
        self.size = 100.0
        self.fhist = collections.deque()      # (t, looks_fallen)
        self.yhist = collections.deque()      # (t, level_y)
        self.hhist = collections.deque()      # (t, hand_raised) - rolling window for "I'm OK"
        self.standing_height = None           # body height while upright (for drop detection)
        self.impact_at = None
        self.fall_started = None
        self.countdown_start = None
        self.alert_at = None
        self.safe_until = 0.0
        self.last_ask = 0.0
        self.last_remind = 0.0
        self.upright_since = None
        self.acked_by = None                  # caregiver who said "on my way"
        self.label = 'Normal'
        self.color = GREEN
        self.debug = ''
        self.name = None                      # set once face ID recognises a registered person
        self.name_checked_at = 0.0            # when we last tried (0 = never)
        self.activity = None                  # last behaviour-tracking label, e.g. "sitting
                                                # (reading)" - set by app.py's track_behavior(),
                                                # shown live on screen (see draw_people())
        self.area = None                      # last named zone/area from behaviour tracking

    # ------------------------------------------------------------------
    @property
    def needs_help(self):
        return self.state == EMERGENCY

    @property
    def display(self):
        """What to call this person in alerts, voice and spoken text: their real name once
        face ID has pinned one, otherwise a plain "Someone" - a tracker-id number like
        "Person 1004" means nothing to whoever is reading or hearing the alert."""
        return self.name or "Someone"

    def _set(self, label, color):
        self.label, self.color = label, color

    def _reset_fall(self):
        self.fall_started = None
        self.countdown_start = None
        self.alert_at = None
        self.last_ask = 0.0
        self.last_remind = 0.0
        self.acked_by = None
        self.impact_at = None

    def mark_safe(self, now, hold):
        """Hand raised, OK button, keyboard or caregiver 'resolved'. Returns True if an
        alarm had already gone off (so a follow-up message should be sent)."""
        was_alert = self.state == EMERGENCY
        if self.state in (POSSIBLE, ASKING, EMERGENCY, SAFE):
            self.state = SAFE
            self.safe_until = now + hold
            self._reset_fall()
            self.fhist.clear()
            self.hhist.clear()
        return was_alert

    # ------------------------------------------------------------------
    def _track_drop(self, pose, now, d):
        """Detects a fast drop of the hips = an impact, the signature of a real fall
        (lying down on purpose is slow).

        Only trusted when the hips are actually visible and the person was seen standing
        before: the body centre jumps whenever legs come into or leave the picture, which
        made the old version report "fast drop" over 1000 times in one afternoon."""
        if pose['upright'] and pose['height'] > 0:
            h = pose['height']
            self.standing_height = h if self.standing_height is None else 0.8 * self.standing_height + 0.2 * h
        if not pose.get('hip_seen', True):
            self.yhist.clear()                         # no hips -> no reliable height signal
            return
        self.yhist.append((now, pose['level_y']))
        while self.yhist and now - self.yhist[0][0] > d['drop_window']:
            self.yhist.popleft()
        if len(self.yhist) >= 3 and self.standing_height and not pose['upright']:
            highest = min(y for _, y in self.yhist)        # image y grows downwards
            if pose['level_y'] - highest > d['drop_frac'] * self.standing_height:
                if self.impact_at is None or now - self.impact_at > d['drop_window']:
                    log.debug("Person %s: fast drop detected (possible impact)", self.pid)
                self.impact_at = now

    def _getting_up(self, pose, d):
        if len(self.yhist) < 3:
            return False
        lowest = max(y for t, y in self.yhist if self.yhist[-1][0] - t <= 1.0)
        ref = self.standing_height or pose['size']
        return lowest - pose['level_y'] > d['rise_frac'] * ref

    def _hand_confirmed(self, pose, now, d):
        """"I'm OK" = the hand looked raised for a real SHARE of the last hand_hold_time
        seconds (same majority-vote idea as the fall confirmation above), not every single
        frame in a row. A phone camera + a fast pose model drops the odd frame even while a
        hand genuinely stays up (motion blur, a wrist dipping just under the confidence
        floor for one frame) - requiring an unbroken streak made a real confirmation take
        far longer than hand_hold_time suggests, or never land before the next "are you
        okay?" fired again. A brief, isolated flicker (someone adjusting their blanket, not
        actually answering) still correctly fails: right after it, the window is mostly
        the frames from before it, so the share stays low."""
        window = d['hand_hold_time']
        self.hhist.append((now, bool(pose['hand_raised'])))
        while self.hhist and now - self.hhist[0][0] > window:
            self.hhist.popleft()
        if not self.hhist:
            return False
        window_full = now - self.hhist[0][0] >= 0.8 * window
        frac = sum(1 for _, h in self.hhist if h) / len(self.hhist)
        return window_full and frac >= d['hand_confirm_ratio']

    # ------------------------------------------------------------------
    def update(self, pose, now, cfg, in_zone=False):
        """Advance the state machine with one frame. Returns a list of event names:
        IMPACT, FALL, ASK, SOS, REMIND, RESPONDED, RECOVERED, SAFE_CONFIRMED."""
        d, a = cfg['detection'], cfg['alert']
        events = []
        self.last_seen = now
        was_impact = self.impact_at
        self._track_drop(pose, now, d)
        if self.impact_at and self.impact_at != was_impact and self.state == NORMAL:
            events.append('IMPACT')

        fallen = pose['is_fallen'] and not in_zone
        recent_impact = self.impact_at is not None and now - self.impact_at < d['drop_window'] + d['slow_confirm_time']
        confirm_time = d['impact_confirm_time'] if recent_impact else d['slow_confirm_time']

        self.fhist.append((now, fallen))
        while self.fhist and now - self.fhist[0][0] > confirm_time:
            self.fhist.popleft()
        frac = sum(1 for _, f in self.fhist if f) / len(self.fhist)
        window_full = now - self.fhist[0][0] >= 0.8 * confirm_time

        hand_ok = self._hand_confirmed(pose, now, d)
        self.debug = (f"torso {pose['torso_angle']:.0f}" if pose['torso_angle'] is not None else "torso ?") + \
                     (f" legs {pose['leg_angle']:.0f}" if pose['leg_angle'] is not None else " legs ?") + \
                     f" w/h {pose['ratio']:.2f}" + \
                     (f" head {pose['head_angle']:.0f}" if pose.get('head_angle') is not None else "") + (" IMPACT" if recent_impact else "") + (" zone" if in_zone else "")

        # Once the countdown has started, ONLY a confirmation stops it: a raised hand
        # (lying OR standing), the OK button, the O key or a caregiver. Getting up is
        # not enough - the person may be hurt, dizzy, or fall again.
        locked = a.get('require_confirmation', True) and self.state in (ASKING, EMERGENCY)
        if locked and hand_ok:
            was_alert = self.mark_safe(now, a['safe_hold_time'])
            events.append('RESPONDED' if was_alert else 'SAFE_CONFIRMED')
            self._set('SAFE (hand raised)', GREEN)
            return events

        # ---------------- upright / not fallen ----------------
        if not fallen and not locked:
            if self.upright_since is None:
                self.upright_since = now
            if self.state in (ASKING, EMERGENCY, SAFE):
                if now - self.upright_since >= d['recover_time']:
                    if self.state == EMERGENCY:
                        events.append('RECOVERED')
                    self.state = NORMAL
                    self._reset_fall()
                    self.safe_until = 0.0
                    self._set('Normal', GREEN)
                else:
                    self._set('Checking...', YELLOW)
                return events
            if self.state == POSSIBLE and frac < 0.5:
                self.state = NORMAL
                self._reset_fall()
            self._set('Resting (zone)' if in_zone and pose['is_fallen'] else
                      ('Possible fall...' if self.state == POSSIBLE else 'Normal'),
                      GREY if in_zone and pose['is_fallen'] else (YELLOW if self.state == POSSIBLE else GREEN))
            return events

        # ---------------- looks fallen (or countdown locked) ----------------
        self.upright_since = None
        if self.fall_started is None:
            self.fall_started = now

        if hand_ok and self.state in (POSSIBLE, ASKING, EMERGENCY):
            was_alert = self.mark_safe(now, a['safe_hold_time'])
            events.append('RESPONDED' if was_alert else 'SAFE_CONFIRMED')
            self._set('SAFE (hand raised)', GREEN)
            return events

        if self.state == SAFE:
            if now < self.safe_until:
                self._set(f"SAFE (re-check in {int(self.safe_until - now)}s)", GREEN)
                return events
            self.state = POSSIBLE                       # still on the floor: ask again
            self.fhist.clear()
            self.fhist.append((now, True))
            log.info("Person %s still down after safe period - asking again", self.pid)

        if self.state == NORMAL:
            self.state = POSSIBLE

        if self.state == POSSIBLE:
            if not (window_full and frac >= d['fall_ratio']):
                self._set('Possible fall...', YELLOW)
                return events
            if self._getting_up(pose, d):
                self._set('Getting up...', YELLOW)
                return events
            self.state = ASKING
            self.countdown_start = now
            events.append('FALL')
            log.warning("Person %s: fall confirmed (%s) - asking if OK", self.pid,
                        'impact' if recent_impact else 'slow')

        if self.state == ASKING:
            elapsed = now - self.countdown_start
            if not locked and self._getting_up(pose, d):
                self._set('Getting up...', YELLOW)
                return events
            if elapsed > a['timeout']:
                self.state = EMERGENCY
                self.alert_at = now
                self.last_remind = now
                events.append('SOS')
            else:
                if now - self.last_ask >= cfg['voice']['repeat']:
                    self.last_ask = now
                    events.append('ASK')
                hint = ' - raise your hand' if not fallen else ''
                self._set(f"ARE YOU OKAY? ({max(0, math.ceil(a['timeout'] - elapsed))}s){hint}", ORANGE)
                return events

        # EMERGENCY
        since = int(now - self.alert_at)
        if a['reminder_interval'] and not self.acked_by and now - self.last_remind >= a['reminder_interval']:
            self.last_remind = now
            events.append('REMIND')
        elif now - self.last_ask >= cfg['voice']['repeat']:
            self.last_ask = now
            events.append('ASK')
        who = f" - {self.acked_by} coming" if self.acked_by else ''
        self._set(f"EMERGENCY! {since}s{who}", RED)
        return events


    def tick_unseen(self, now, cfg):
        """Called for a person who was NOT visible this frame (walked out of view,
        hidden behind furniture). Their countdown keeps running and still ends in an SOS."""
        a = cfg['alert']
        if self.state == ASKING and now - self.countdown_start > a['timeout']:
            self.state = EMERGENCY
            self.alert_at = self.last_remind = now
            self._set("EMERGENCY! (out of view)", RED)
            return ['SOS']
        if self.state == EMERGENCY and a['reminder_interval'] and not self.acked_by \
                and now - self.last_remind >= a['reminder_interval']:
            self.last_remind = now
            return ['REMIND']
        return []


class People:
    """Everyone in the room, with id assignment, re-identification and pruning."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.people = {}
        self._next_id = 1000

    def __len__(self):
        return len(self.people)

    def values(self):
        return self.people.values()

    def get(self, pid):
        return self.people.get(pid)

    def visible(self, now, within=1.0):
        return [p for p in self.people.values() if now - p.last_seen <= within]

    def assign_ids(self, boxes, now):
        """For frames where the tracker gives no ids (common for a person lying on the
        floor): match each box to the nearest recently seen person."""
        ids, used = [], set()
        for box in boxes:
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            size = max(box[2] - box[0], box[3] - box[1], 1.0)
            best, best_d = None, self.cfg['detection']['track_match_frac'] * size
            for pid, p in self.people.items():
                if pid in used or p.center is None or now - p.last_seen > 3:
                    continue
                dist = math.hypot(p.center[0] - cx, p.center[1] - cy)
                if dist < best_d:
                    best, best_d = pid, dist
            if best is None:
                best = self._next_id
                self._next_id += 1
            used.add(best)
            ids.append(best)
        return ids

    def get_or_create(self, pid, center, size, now):
        """A NEW id close to someone who is down and just vanished is the same person
        (trackers often swap ids when a body goes horizontal). Without this, every id
        switch restarted the countdown and sent a duplicate SOS."""
        if pid in self.people:
            return self.people[pid]
        d = self.cfg['detection']
        best, best_d = None, d['track_match_frac'] * max(size, 1.0) * 1.5
        for old in self.people.values():
            if old.state == NORMAL or old.center is None:
                continue
            gone_for = now - old.last_seen
            if gone_for < 0.2 or gone_for > d['reid_window']:
                continue
            dist = math.hypot(old.center[0] - center[0], old.center[1] - center[1])
            if dist < best_d:
                best, best_d = old, dist
        if best is not None:
            log.info("Track %s re-identified as earlier person %s (%s)", pid, best.pid, best.state)
            del self.people[best.pid]
            best.pid = pid
            self.people[pid] = best
            return best
        p = Person(pid, now)
        self.people[pid] = p
        return p

    def prune(self, now):
        a = self.cfg['alert']
        for pid in list(self.people):
            p = self.people[pid]
            if p.state in (EMERGENCY, ASKING) and a.get('require_confirmation', True):
                continue                  # never forget someone who hasn't confirmed they're OK
            limit = a['emergency_track_timeout'] if p.state in (EMERGENCY, ASKING) else a['stale_track_timeout']
            if now - p.last_seen > limit:
                if p.state == EMERGENCY:
                    log.warning("Person %s in EMERGENCY not seen for %ss - dropping track", pid, int(limit))
                del self.people[pid]

    def confirm_safe_all(self, now, source='button'):
        """OK button / keyboard / caregiver 'resolved'. Returns ids whose alarm had fired."""
        responded = []
        for p in self.people.values():
            if p.state in (POSSIBLE, ASKING, EMERGENCY):
                if p.mark_safe(now, self.cfg['alert']['safe_hold_time']):
                    responded.append(p.pid)
                log.info("Person %s marked safe (%s)", p.pid, source)
        return responded

    def tick_unseen(self, seen_ids, now):
        """Returns [(event, person)] for people in a countdown who are out of view."""
        out = []
        for p in list(self.people.values()):
            if p.pid not in seen_ids:
                out += [(e, p) for e in p.tick_unseen(now, self.cfg)]
        return out

    def acknowledge(self, who):
        n = 0
        for p in self.people.values():
            if p.state == EMERGENCY:
                p.acked_by = who
                n += 1
        return n

    @property
    def any_emergency(self):
        return any(p.state == EMERGENCY for p in self.people.values())

    @property
    def any_asking(self):
        return any(p.state == ASKING for p in self.people.values())

    def summary(self):
        return [{'id': p.pid, 'state': p.state, 'label': p.label, 'name': p.display}
                for p in self.people.values()]
