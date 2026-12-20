"""Classifies what someone is doing - standing, sitting, walking, running, jumping, lying,
bending - from pose keypoints alone (shoulders, hips, knees, ankles - the same 17-point
skeleton fall_logic.py already uses for falls), plus how their body's centre has moved
over the last second or so. No trained classifier: geometry only, in the same spirit (and
reusing analyze_pose()'s own output) as the fall detector next door, so it's cheap enough
to run every frame for every person in the room on a CPU with no GPU.

Feeds safeguard/behavior_db.py's per-person, per-area activity log and visit tracking
(see run.py's "behaviour report" and the README). A lightweight object-assist detector
(book / phone / laptop - see safeguard/object_assist.py) can refine STANDING, SITTING,
WALKING or RUNNING into "sitting (reading)", "standing (laptop)", "walking (phone)",
"running (phone)" etc. by passing `assist_hint` to BehaviorTracker.update() - someone can
be looking at their phone while standing at a desk, walking across the room or jogging in
place, not just while seated. LYING, BENDING and JUMPING never get a hint (lying is
fall-adjacent and best left alone; bending and jumping are both too brief, and too
unlikely to involve actually reading something, for a hint to mean anything). This module
works fine on its own without a hint at all.

RUNNING and JUMPING, like WALKING, are both derived from how the body's centre has moved
over a short recent window, not from a single frame's geometry alone - see
BehaviorTracker.update(). RUNNING is the same horizontal-movement signal as WALKING, just
past a much higher speed threshold (`run_move_frac`). JUMPING instead looks for a quick
*vertical* bounce - the body's centre moving up and back down within a shorter window
(`jump_window`) - while the single-frame geometry still reads as upright (STANDING), not a
bend, a sit, or a fall; see the `detection`/`behavior` settings in config.py for both.
"""
import collections
import logging

from .pose import angle_3pt, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANKLE, R_ANKLE

log = logging.getLogger('safeguard')

STANDING, SITTING, WALKING, RUNNING, JUMPING, LYING, BENDING = (
    'standing', 'sitting', 'walking', 'running', 'jumping', 'lying', 'bending')
ALL_ACTIVITIES = (STANDING, SITTING, WALKING, RUNNING, JUMPING, LYING, BENDING)


def _kpt_ok(kpts, conf, i, thr):
    return conf[i] >= thr and not (kpts[i][0] == 0 and kpts[i][1] == 0)


def knee_angle(kpts, conf, thr):
    """Average hip-knee-ankle angle over whichever leg(s) are confidently visible - near
    180 deg = the leg is straight (standing, walking), well under that = bent (sitting,
    crouching). None if neither leg has all three points visible."""
    angles = []
    for hip, knee, ankle in ((L_HIP, L_KNEE, L_ANKLE), (R_HIP, R_KNEE, R_ANKLE)):
        if _kpt_ok(kpts, conf, hip, thr) and _kpt_ok(kpts, conf, knee, thr) and _kpt_ok(kpts, conf, ankle, thr):
            a = angle_3pt(kpts[hip], kpts[knee], kpts[ankle])
            if a is not None:
                angles.append(a)
    return sum(angles) / len(angles) if angles else None


def classify_frame(pose, bcfg, knee_ang=None):
    """One frame's best-guess activity (standing/sitting/lying/bending - WALKING, RUNNING
    and JUMPING are all decided separately, from movement over time, see
    BehaviorTracker.update()), from analyze_pose()'s own output plus the knee angle above.
    Pure function, no history - the single source of truth for "what does this one frame
    look like"."""
    if pose['is_fallen']:
        return LYING
    torso = pose['torso_angle']
    if torso is not None and torso < bcfg['bend_torso_max']:
        # Upright fall checks already said "no" above, so a torso this tilted is someone
        # bending over at the hips (reaching, picking something up) rather than a fall.
        return BENDING
    if knee_ang is not None and knee_ang < bcfg['knee_bent_angle']:
        return SITTING
    return STANDING


class _PersonState:
    __slots__ = ('chist', 'raw_hist', 'standing_height', 'activity', 'activity_since')

    def __init__(self, now):
        self.chist = collections.deque()      # (t, cx, cy) - recent body-centre positions
        self.raw_hist = collections.deque()    # (t, raw_label) - majority-voted into .activity
        self.standing_height = None
        self.activity = STANDING
        self.activity_since = now


class BehaviorTracker:
    """One of these per SafeGuard run (like fall_logic.People). update() is called once
    per visible person per frame and returns their current (smoothed) activity label.
    Keyed by whatever the caller already uses to identify a person - the pinned face-ID
    name when one is known, otherwise the pose tracker's own id - entirely up to the
    caller; this class doesn't care which."""

    def __init__(self):
        self._people = {}

    def forget(self, key):
        """Drops a person's history (they left the room) so a later, unrelated person who
        happens to get the same tracker id doesn't inherit stale movement/activity data."""
        self._people.pop(key, None)

    def since(self, key):
        """How long (seconds, as a now - since_ts timestamp) the person's CURRENT activity
        has been going on, or None if we've never seen them."""
        st = self._people.get(key)
        return st.activity_since if st else None

    def update(self, key, kpts, conf, pose, now, bcfg, assist_hint=None):
        st = self._people.setdefault(key, _PersonState(now))

        if pose['upright'] and pose['height'] > 0:
            h = pose['height']
            st.standing_height = h if st.standing_height is None else \
                0.8 * st.standing_height + 0.2 * h

        knee_ang = knee_angle(kpts, conf, bcfg['min_kpt_conf'])
        raw = classify_frame(pose, bcfg, knee_ang)

        # One deque of recent (t, cx, cy) feeds both the horizontal walk/run check and the
        # vertical jump check below, so it has to be kept long enough for whichever of
        # move_window/jump_window is larger - jump_window defaults shorter (a bounce is
        # quick), but a user could raise it past move_window, so don't assume either order.
        jump_window = bcfg.get('jump_window', 0)
        hist_window = max(bcfg['move_window'], jump_window)
        st.chist.append((now, pose['cx'], pose['cy']))
        while st.chist and now - st.chist[0][0] > hist_window:
            st.chist.popleft()

        if raw == STANDING:
            # Horizontal movement over move_window: walking, or - past a much higher
            # speed - running.
            move_pts = [p for p in st.chist if now - p[0] <= bcfg['move_window']]
            if len(move_pts) >= 2 and now - move_pts[0][0] >= 0.5 * bcfg['move_window']:
                t0, x0, y0 = move_pts[0]
                moved = ((pose['cx'] - x0) ** 2 + (pose['cy'] - y0) ** 2) ** 0.5
                size = pose['size'] or 1.0
                if moved / size > bcfg['run_move_frac']:
                    raw = RUNNING
                elif moved / size > bcfg['walk_move_frac']:
                    raw = WALKING

            # A quick vertical bounce - the body's centre moving up and back down within a
            # much shorter window - reads as jumping instead, taking priority over whatever
            # the horizontal check above just said. Gated on raw == STANDING up top (legs
            # not bent, torso not tilted, not already a fall), the same way WALKING/RUNNING
            # are, so this never fires for a sit, a bend, or an actual fall.
            jump_pts = [p for p in st.chist if now - p[0] <= jump_window]
            if len(jump_pts) >= 2 and now - jump_pts[0][0] >= 0.5 * jump_window:
                ys = [p[2] for p in jump_pts]
                size = pose['size'] or 1.0
                if (max(ys) - min(ys)) / size > bcfg['jump_move_frac']:
                    raw = JUMPING

        st.raw_hist.append((now, raw))
        while st.raw_hist and now - st.raw_hist[0][0] > bcfg['smooth_window']:
            st.raw_hist.popleft()
        smoothed = collections.Counter(a for _, a in st.raw_hist).most_common(1)[0][0]

        if smoothed in (STANDING, SITTING, WALKING, RUNNING) and assist_hint:
            smoothed = f"{smoothed} ({assist_hint})"

        if smoothed != st.activity:
            st.activity = smoothed
            st.activity_since = now
        return st.activity
