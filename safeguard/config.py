"""
All settings live here as defaults. Override any of them in config.json (same keys,
nested the same way) - you never need to edit the code.

Secrets (Telegram token / chat ids) can also come from environment variables:
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_IDS (comma separated)
"""
import copy
import json
import logging
import os

log = logging.getLogger('safeguard')

DEFAULTS = {
    "arduino": {
        "enabled": True,
        "port": "auto",            # "auto" or e.g. "COM10" / "/dev/ttyUSB0"
        "baud": 9600,
        "ping_interval": 2.0,      # heartbeat so the Arduino can show a fault if the PC dies
        "reconnect_interval": 3.0  # seconds between reconnect attempts after USB loss
    },
    "camera": {
        "source": 0,               # webcam index, video file path or rtsp:// url
        "width": 640,              # 1280x720 looks nicer but roughly quadruples decode/
        "height": 480,             # copy/draw cost per frame for no detection benefit -
        "mirror": True,            # the model resizes to "imgsz" either way (see below)
        "always_on": False         # True = camera never sleeps (ignore the IR sensor for starting)
    },
    "model": {
        "backend": "yolo",         # "yolo" (multi-person, recommended) or "mediapipe"
        "yolo_path": "yolov8n-pose.pt",   # n = nano: 2-3x faster than s on a CPU with no
                                    # GPU, for a small accuracy cost. Use "yolov8s-pose.pt"
                                    # instead if the PC is fast enough (has a GPU, or a
                                    # recent multi-core CPU) and you want more accuracy.
        "mediapipe_path": "pose_landmarker_lite.task",
        "mediapipe_max_people": 3,
        "device": "auto",          # "auto", "cpu", "cuda", "0", "mps"
        "imgsz": 416,              # 640 (the ultralytics default) is noticeably slower on
                                    # a CPU for not much accuracy gain at typical room
                                    # distances; try 320 if a low-end PC still lags.
        "detect_conf": 0.30,
        "min_person_conf": 0.45,
        "min_box_frac": 0.02
    },
    "detection": {
        "torso_fall_angle": 40,    # deg from horizontal (90 upright, 0 flat)
        "leg_fall_angle": 55,
        "wide_ratio": 1.3,
        "box_only_ratio": 2.2,     # only when almost no keypoints: box must be THIS flat (box includes arms)
        "head_up_angle": 55,       # head above shoulders steeper than this = upright (vetoes a fall)
        "head_side_angle": 30,     # head beside the shoulders flatter than this = lying (no hips visible)
        "min_kpt_conf": 0.30,
        "spread_kpt_conf": 0.25,
        "fall_ratio": 0.80,        # share of recent frames that must look fallen
        "impact_confirm_time": 1.0,  # fast drop seen -> confirm quickly
        "slow_confirm_time": 4.0,    # lay down slowly (no drop) -> wait longer before asking
        "drop_frac": 0.40,         # hips dropped this share of standing height ...
        "drop_window": 1.0,        # ... within this many seconds = impact
        "rise_frac": 0.25,
        "recover_time": 1.5,
        "hand_kpt_conf": 0.22,     # confidence floor just for the wrist/elbow "I'm OK" check -
                                    # looser than min_kpt_conf on purpose: a missed confirmation
                                    # leaves someone stuck in the countdown, which is worse than
                                    # the odd noisy frame (the hold window below already filters that)
        "hand_hold_time": 0.6,     # hand must look raised for at least this big a SHARE of the
                                    # last hand_hold_time seconds (see hand_confirm_ratio) -
                                    # not every single frame in a row: a real-world camera/pose
                                    # model drops the occasional frame even while a hand genuinely
                                    # stays up, so requiring an unbroken streak made a real "I'm
                                    # OK" take much longer than this number suggests, or never
                                    # land at all
        "hand_confirm_ratio": 0.6,  # share of frames in that window that must show the hand up
        "track_match_frac": 0.8,
        "reid_window": 5.0,        # a new track id near a lost fallen person inherits its state
        "ignore_zones": []         # bed/sofa etc, drawn with --zones: either a bare polygon
                                    # [[x,y],...] in 0..1 coords, or {"name": "Bed",
                                    # "points": [[x,y],...]} once it's been given a name -
                                    # a name lets behaviour tracking say WHICH area/room a
                                    # person is in (see safeguard/behavior.py); unnamed
                                    # zones still suppress falls there exactly as before,
                                    # they just count as "General area"
    },
    "alert": {
        "timeout": 10,             # seconds to respond before SOS
        "require_confirmation": True,  # once asked, only a raised hand / OK button / caregiver
                                       # stops the countdown - getting up does NOT cancel it
        "safe_hold_time": 60,
        "reminder_interval": 60,   # re-alert caregiver every N s while unanswered (0=off)
        "stale_track_timeout": 30,
        "emergency_track_timeout": 300,
        "idle_timeout": 60         # room empty this long -> sleep until IR triggers again
    },
    "voice": {
        "enabled": True,
        "ask": "Are you okay? Please raise your hand or press the okay button.",
        "alert": "No response. Alerting your caregiver now.",
        "safe": "Thank you. Glad you are okay.",
        "repeat": 7,               # ask again every N seconds until they answer
        "rate": 150
    },
    "telegram": {
        "enabled": True,
        "token": "",
        "chat_ids": [],            # one or more caregivers
        "send_video": True,        # short clip of the fall with the alert
        "commands": True,          # caregivers can reply /status /ok /pause ...
        "startup_message": True,
        "critical_retry_minutes": 30   # keep retrying SOS / HELP alerts this long when the internet is down
    },
    "recording": {
        "pre_seconds": 6,
        "post_seconds": 4,
        "fps": 10,
        "width": 640
    },
    "privacy": {
        "blur_faces": False,       # blur faces in saved / sent pictures
        "skeleton_only": False     # send a skeleton drawing instead of the real picture
    },
    "dashboard": {
        "enabled": True,
        "host": "127.0.0.1",       # "0.0.0.0" to view from a phone on the same Wi-Fi
        "port": 8080,
        "password": ""             # set one if host is 0.0.0.0
    },
    "face_id": {
        "enabled": True,
        # Folder of the face_recognition_system project - its people (faces.db) and its
        # lightweight face model are reused here, nothing is duplicated. Set this to where
        # that project actually lives on this PC.
        "project_dir": "../face_recognition_system",
        "backend": "opencv",       # "opencv" (no TensorFlow - recommended) or "deepface"
        "recheck_interval": 600,   # once a face is matched to a name, trust it this long (10 min)
        "retry_interval": 3,       # seconds between tries while someone is still unidentified
        "min_face_px": 40,
        "track_presence": True,    # also run that project's OWN "who's in the room, for how
                                    # long" tracking (entry/exit times, auto-enrolling
                                    # strangers, feeding its reports) using SafeGuard's own
                                    # camera - so you don't also need to run that project's
                                    # monitor.py, which would just fight SafeGuard for the
                                    # same camera. If monitor.py (or a second SafeGuard) is
                                    # already running, this quietly leaves it to them.
        "camera_name": None        # room name saved with each visit (defaults to that
                                    # project's own CAMERA_NAME setting)
    },
    "behavior": {
        "enabled": True,           # standing/sitting/walking/running/jumping/lying/bending +
                                    # which named zone (see --zones), logged to behavior.db -
                                    # see safeguard/behavior.py and safeguard/behavior_db.py
        "min_kpt_conf": 0.30,       # same idea as detection.min_kpt_conf, just for the knee angle
        "knee_bent_angle": 150,    # hip-knee-ankle angle below this = legs bent = sitting
        "bend_torso_max": 65,      # torso angle (deg from horizontal) below this, and not
                                    # already a fall, = bending over at the hips
        "move_window": 1.0,        # seconds of recent body-centre history used to spot walking/running
        "walk_move_frac": 0.5,     # must move at least this many "body heights" within
                                    # move_window, while standing, to count as walking
        "run_move_frac": 1.1,      # must move at least this many "body heights" within
                                    # move_window to count as running rather than walking -
                                    # well above walk_move_frac, so a brisk walk never crosses it
        "jump_window": 0.6,        # seconds of recent body-centre history checked for a quick
                                    # vertical bounce (jumping), separate from move_window above
        "jump_move_frac": 0.35,    # vertical range within jump_window, as a fraction of body
                                    # size, that counts as a jump rather than standing in place
        "smooth_window": 1.2       # seconds of recent per-frame guesses majority-voted
                                    # into the activity that actually gets reported/logged
    },
    "hazard": {
        "enabled": True,           # Telegram message + spoken warning when the fire or gas
                                    # sensor trips (see arduino/room_safety_monitor.ino and
                                    # app.py's handle_hazard_and_occupancy()). Only turns the
                                    # PC-side notification off - the buzzer, the dedicated red
                                    # LED and the door are driven straight off the sensor by
                                    # the Arduino itself and keep working even with this False,
                                    # or with the PC/USB disconnected entirely.
        "fire_message": "Fire sensor triggered in the room!",
        "gas_message": "Gas leak detected in the room!",
        "fire_voice": "Fire detected! Please evacuate the room.",
        "gas_voice": "Gas leak detected! Please evacuate the room."
    },
    "occupancy": {
        "enabled": True            # count people in/out with the door's PIR (entry, +1) and
                                    # IR (exit, -1) sensors, never below zero. Shown on screen
                                    # and in the dashboard. False ignores those two sensors
                                    # entirely - the door itself still opens for them either way,
                                    # that part is handled on the Arduino, not gated by this.
    },
    "object_assist": {
        "enabled": True,           # a small extra object detector that turns a plain
                                    # "sitting" into "sitting (reading)" / "(phone)" /
                                    # "(laptop)" - only ever runs for someone who already
                                    # looks seated, on a small crop around them, at most
                                    # once every `interval` seconds per person
        "model_path": "yolov8n.pt",  # COCO-pretrained, NOT the -pose one above - a plain
                                    # object detector. ultralytics downloads it on first
                                    # use if it isn't already sitting next to the script.
        "device": "auto",
        "imgsz": 320,
        "conf": 0.40,
        "interval": 2.0
    },
    "ui": {
        "show_window": True,
        "debug_overlay": True,
        "show_behavior": True,  # show a person's current area/activity ("Desk - sitting
                                 # (reading)") as a second line on screen, live - see
                                 # section 12 / behavior.py. False hides just this line.
        "key_ir": "i", "key_safe": "o", "key_quit": "q", "key_pause": "p"
    },
    "paths": {
        "incident_dir": "incidents",
        "log_file": "room_safety.log",
        "events_csv": "incidents/events.csv",
        "behavior_db": "behavior.db"   # who was where, doing what, and for how long - see
                                        # safeguard/behavior_db.py. Separate from that other
                                        # project's own faces.db - nothing is shared between them.
    }
}


class Config(dict):
    """dict with attribute access: cfg.alert.timeout"""
    def __getattr__(self, k):
        try:
            v = self[k]
        except KeyError:
            raise AttributeError(k)
        return Config(v) if isinstance(v, dict) and not isinstance(v, Config) else v

    def __setattr__(self, k, v):
        self[k] = v


def _merge(base, override):
    for k, v in override.items():
        if k.startswith('_'):
            continue
        if k not in base:
            log.warning("config.json: unknown setting '%s' ignored", k)
            continue
        if isinstance(base[k], dict) and isinstance(v, dict):
            _merge(base[k], v)
        else:
            base[k] = v


def _wrap(d):
    return Config({k: _wrap(v) if isinstance(v, dict) else v for k, v in d.items()})


def load_config(path='config.json'):
    data = copy.deepcopy(DEFAULTS)
    if path and os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            _merge(data, json.load(f))
        log.info("Loaded settings from %s", path)
    elif path:
        log.info("No %s found - using default settings", path)

    tok = os.environ.get('TELEGRAM_BOT_TOKEN')
    ids = os.environ.get('TELEGRAM_CHAT_IDS') or os.environ.get('TELEGRAM_CHAT_ID')
    if tok:
        data['telegram']['token'] = tok
    if ids:
        data['telegram']['chat_ids'] = [i.strip() for i in ids.split(',') if i.strip()]
    if isinstance(data['telegram']['chat_ids'], (str, int)):
        data['telegram']['chat_ids'] = [data['telegram']['chat_ids']]
    data['telegram']['chat_ids'] = [str(i) for i in data['telegram']['chat_ids']]
    return _wrap(data)


def save_zones(path, zones):
    """Writes only detection.ignore_zones into config.json, keeping everything else.
    zones: a list of either bare [[x,y],...] polygons or {"name": ..., "points": [...]}
    dicts - see the comment on DEFAULTS["detection"]["ignore_zones"] above."""
    data = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    data.setdefault('detection', {})['ignore_zones'] = zones
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)
