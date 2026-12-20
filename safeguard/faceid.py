"""Puts a name to a face, and (optionally) tracks who is in the room and for how long -
by reusing the face_recognition_system project instead of duplicating any of its code.
That project keeps the list of named people (faces.db), the lightweight face model, and
the visit-tracking/auto-enrolment logic; SafeGuard just asks it "who is this?"
occasionally, and feeds it camera frames so its own presence/visit tracking and reports
keep working too - all on SafeGuard's one camera, in SafeGuard's one process.

identify() puts a name to a specific person SafeGuard's pose tracker already has, and is
only called by app.py when that person is due a check (new person, or their pinned name
is old enough to re-check) - see SafeGuard.maybe_identify(). track_presence() is the
other project's OWN "who's in the room" tracking (entry/exit times, auto-enrolling
strangers with a V-code, feeding its reports) - call it once per camera frame; it
throttles itself to that project's own pace internally, so it's cheap to call every time.

Running that project's own monitor.py AT THE SAME TIME as SafeGuard would have both
programs fight over the one physical camera (and double the face-model memory). So
track_presence() claims the same local-port lock monitor.py uses to stop a second copy
of itself - if monitor.py (or a second SafeGuard) is already running, SafeGuard notices,
leaves presence tracking to whichever one got there first, and still keeps identifying
people for fall alerts.

If the other project's folder is missing, or its lightweight model can't start, all of
this quietly switches itself off and SafeGuard keeps working exactly as before (falls
are still caught; only the name - and the other project's visit tracking - is missing).
"""
import importlib.util
import logging
import os
import socket
import sys
import time

log = logging.getLogger('safeguard')

_bridge = None            # None = not tried yet, False = tried and failed, dict = ready
_REFRESH_NAMES_EVERY = 60.0   # seconds - picks up a rename / new registration without a restart
_PRESENCE_LOCK_PORT = 50573   # the exact port face_recognition_system's monitor.py binds
_presence_lock = None         # the socket SafeGuard holds while it owns that lock


def _load_module(name, path):
    """Loads one .py file from the other project under an explicit module name, so its
    own top-level `import config` / `import db` resolve to ITS files, not SafeGuard's."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _start(fcfg):
    """Loads the other project once. Returns the bridge dict, or False if it couldn't."""
    project_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', fcfg['project_dir'])) \
        if not os.path.isabs(fcfg['project_dir']) else fcfg['project_dir']
    cfg_path = os.path.join(project_dir, 'config.py')
    if not os.path.exists(cfg_path):
        log.warning("face_id.project_dir (%s) doesn't look like the face_recognition_system "
                    "project (no config.py there) - person names are OFF. Fix the path in "
                    "config.json.", project_dir)
        return False
    try:
        if project_dir not in sys.path:
            sys.path.insert(0, project_dir)
        fr_config = _load_module('config', cfg_path)
        fr_config.BACKEND = fcfg.get('backend', 'opencv')
        fr_db = _load_module('db', os.path.join(project_dir, 'db.py'))
        fr_db.init()                            # creates faces.db / tables if not already there
        fr_engine = _load_module('engine', os.path.join(project_dir, 'engine.py'))
        # "opencv" (default): pure OpenCV, no TensorFlow/PyTorch - light enough for a
        # low-end PC. "deepface": the project's own heavier, more accurate model.
        analyzer = fr_engine.LiteFaceAnalyzer() if fr_config.BACKEND != 'deepface' \
            else fr_engine.FaceAnalyzer()
        analyzer.warmup()
        gallery = fr_engine.Gallery(analyzer.model)
        log.info("Face ID ready: %s (%s backend, %d named/known face(s)).",
                 project_dir, analyzer.model, gallery.people())
        presence = _start_presence(fcfg, fr_engine, analyzer) if fcfg.get('track_presence', True) else None
        return {'config': fr_config, 'engine': fr_engine, 'analyzer': analyzer,
                'gallery': gallery, 'presence': presence, 'presence_last': 0.0,
                'refreshed': time.monotonic()}
    except Exception as e:
        log.warning("Could not start face ID from %s - person names are OFF: %s", project_dir, e)
        return False


def _start_presence(fcfg, fr_engine, analyzer):
    """Runs the other project's own presence/visit tracking (who's in the room, for how
    long, auto-enrolling strangers, feeding its reports) on SafeGuard's own camera frames -
    so you get that feature WITHOUT also running monitor.py as a second process, which
    would just fight SafeGuard for the one camera. Reuses the already-loaded, already-
    warmed-up analyzer (no second face model loaded). Returns None (not an error - face ID
    for fall alerts still works) if presence tracking couldn't start, most commonly
    because monitor.py (or another SafeGuard) already got there first."""
    global _presence_lock
    guard = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        guard.bind(('127.0.0.1', _PRESENCE_LOCK_PORT))
    except OSError:
        guard.close()
        log.warning("face_recognition_system's own monitor.py (or another copy of "
                    "SafeGuard) already seems to be running - leaving presence/visit "
                    "tracking to it. Fall detection and naming people on a fall still "
                    "work here either way.")
        return None
    try:
        presence = fr_engine.PresenceEngine(camera_name=fcfg.get('camera_name'), analyzer=analyzer)
    except Exception as e:
        guard.close()
        log.warning("Could not start presence/visit tracking (face ID for fall alerts "
                    "still works): %s", e)
        return None
    _presence_lock = guard
    return presence


def _bridge_or_none(fcfg):
    global _bridge
    if _bridge is None:
        _bridge = _start(fcfg)
    if not _bridge:
        return None
    if time.monotonic() - _bridge['refreshed'] > _REFRESH_NAMES_EVERY:
        try:
            _bridge['gallery'].reload()
        except Exception as e:
            log.debug("Face ID gallery refresh failed: %s", e)
        _bridge['refreshed'] = time.monotonic()
    return _bridge


def identify(frame, box, fcfg):
    """frame: the raw BGR camera frame. box: that person's (x1, y1, x2, y2).
    Returns the person's NAME if a registered (named) person is recognised with
    confidence, else None - an unregistered or auto-coded person counts as None too,
    the same as nobody being recognised (SafeGuard only speaks names for people who were
    actually registered by name elsewhere)."""
    br = _bridge_or_none(fcfg)
    if br is None:
        return None
    try:
        x1, y1, x2, y2 = (int(v) for v in box)
        H, W = frame.shape[:2]
        mx, my = int((x2 - x1) * 0.15), int((y2 - y1) * 0.15)
        x1, y1 = max(0, x1 - mx), max(0, y1 - my)
        x2, y2 = min(W, x2 + mx), min(H, y2 + my)
        if x2 <= x1 or y2 <= y1:
            return None
        crop = frame[y1:y2, x1:x2]
        faces = br['analyzer'].analyze(crop, min_px=fcfg.get('min_face_px'))
        if not faces:
            return None
        face = max(faces, key=lambda f: f.box[2] * f.box[3])      # largest face in the crop
        pid, dist, _second = br['gallery'].match(face.emb)
        if pid is not None and dist <= br['config'].threshold() and br['gallery'].is_named(pid):
            return br['gallery'].name(pid)
        return None
    except Exception as e:
        log.debug("Face ID attempt failed: %s", e)
        return None


def track_presence(frame, now, fcfg):
    """Feeds one camera frame into the other project's OWN presence/visit engine (entry /
    exit logging, auto-enrolling strangers with a V-code, feeding its reports) - this is
    what lets that project's "who's in the room" feature keep working from SafeGuard's
    camera, without also running monitor.py as a second process fighting for it.

    Safe to call once per camera frame regardless of state: throttles the actual (heavier)
    whole-frame face analysis to that project's own PROCESS_FPS setting internally, does
    nothing if face ID / presence tracking isn't running, and never raises."""
    br = _bridge_or_none(fcfg)
    if br is None or br.get('presence') is None:
        return
    presence = br['presence']
    interval = 1.0 / max(0.5, getattr(br['config'], 'PROCESS_FPS', 4))
    if now - br['presence_last'] < interval:
        try:
            presence.presence.tick(now)         # still lets stale visits close on time
        except Exception as e:
            log.debug("Presence tick failed: %s", e)
        return
    br['presence_last'] = now
    try:
        presence.process(frame, now)
    except Exception as e:
        log.debug("Presence tracking failed on one frame: %s", e)


def shutdown():
    """Called once when SafeGuard exits. Closes any visits presence tracking left open and
    frees the camera lock, so a later `python monitor.py` (or SafeGuard restart) can claim
    it again. Safe to call even if face ID/presence was never started."""
    global _bridge, _presence_lock
    if _bridge and _bridge.get('presence') is not None:
        try:
            _bridge['presence'].close()
        except Exception as e:
            log.debug("Closing presence visits failed: %s", e)
    if _presence_lock is not None:
        try:
            _presence_lock.close()
        except Exception:
            pass
        _presence_lock = None
