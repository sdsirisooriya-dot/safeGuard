"""Lightweight "what are they doing" detector - book / phone / laptop - that turns a
plain "standing"/"sitting"/"walking" (see safeguard/behavior.py) into "sitting
(reading)", "standing (laptop)" or "walking (phone)" for behaviour tracking. Someone can
be reading, on their phone, or on a laptop while sitting, standing at a desk, or walking
across the room - not just while seated - so this runs for all three.

Reuses the same `ultralytics` package the pose model already depends on, just with a
second, tiny, COCO-pretrained OBJECT model (not the -pose one SafeGuard uses for people).
It's deliberately only ever asked anything when there's a good reason to: the caller
(safeguard/app.py's track_behavior()) only calls hint_for() for someone currently
standing, sitting or walking - never for someone lying down or bending over, where
running a second model would tell us nothing useful. Running a second model on everyone,
every frame, would also cost far more than this feature is worth, so even for an eligible
person it throttles itself to at most once every `interval` seconds, and only looks at a
small crop around that one person, not the whole frame.

If this model can't load (ultralytics missing, no internet for the one-time download of
yolov8n.pt, etc.) this quietly switches itself off - behaviour tracking still works, a
sitting person is just reported as plain "sitting" instead of "sitting (reading)".
"""
import logging

log = logging.getLogger('safeguard')

# COCO-2017 class names (what the default, COCO-pretrained yolov8n.pt already knows,
# with no extra training) mapped to the plain-English hint appended to "sitting". COCO's
# 80 classes have no separate "newspaper" category - visually it's close enough to a book
# (held, flat, rectangular) that the model is expected to call it "book" too, so a folded
# newspaper already reads as "(reading)" through this same entry; there's nothing to add.
HINTS = {'book': 'reading', 'cell phone': 'phone', 'laptop': 'laptop'}

_model = None            # None = not tried yet, False = tried and failed, object = ready
_device = ('cpu', False)
_last = {}               # per-person key -> last time the model actually ran (throttling)


def _get_model(ocfg):
    global _model, _device
    if _model is None:
        try:
            from ultralytics import YOLO
            from .detectors import YoloDetector
            path = ocfg.get('model_path', 'yolov8n.pt')
            _model = YOLO(path)
            _device = YoloDetector._pick_device(ocfg.get('device', 'auto'))
            log.info("Object-assist detector ready (%s) - sitting can now say reading/phone/laptop.", path)
        except Exception as e:
            log.warning("Object-assist detector could not start - sitting will stay plain "
                        "'sitting' instead of saying reading/phone/laptop: %s", e)
            _model = False
    return _model


def hint_for(frame, box, now, key, ocfg):
    """frame: the raw BGR camera frame. box: that person's (x1, y1, x2, y2). key: the
    same per-person key the caller already uses elsewhere (face name or tracker id) -
    only used here to throttle how often the model actually runs, per person.

    Call this ONLY for someone who already looks like a sitting candidate this frame -
    see the module docstring. Returns 'reading' / 'phone' / 'laptop', or None (nothing
    recognised, too soon to check this person again, disabled, or the model couldn't
    load) - never raises."""
    if not ocfg.get('enabled', True):
        return None
    if now - _last.get(key, float('-inf')) < ocfg.get('interval', 2.0):
        return None
    _last[key] = now
    model = _get_model(ocfg)
    if not model:
        return None
    try:
        H, W = frame.shape[:2]
        x1, y1, x2, y2 = (int(v) for v in box)
        mx, my = int((x2 - x1) * 0.25), int((y2 - y1) * 0.15)   # a little slack: a book/
        x1, y1 = max(0, x1 - mx), max(0, y1 - my)                # phone/laptop is often
        x2, y2 = min(W, x2 + mx), min(H, y2 + my)                # held just outside the box
        if x2 <= x1 or y2 <= y1:
            return None
        crop = frame[y1:y2, x1:x2]
        device, half = _device
        results = model.predict(crop, conf=ocfg.get('conf', 0.40), imgsz=ocfg.get('imgsz', 320),
                                 device=device, half=half, verbose=False)
        best, best_conf = None, 0.0
        for r in results:
            if r.boxes is None:
                continue
            names = r.names
            for b in r.boxes:
                cls_id = int(b.cls[0])
                name = names.get(cls_id, '') if isinstance(names, dict) else names[cls_id]
                hint = HINTS.get(name)
                conf = float(b.conf[0])
                if hint and conf > best_conf:
                    best, best_conf = hint, conf
        return best
    except Exception as e:
        log.debug("Object-assist detection failed on one frame: %s", e)
        return None


def forget(key):
    """Drops a person's throttling timer (they left the room), so a later, unrelated
    person who ends up with the same key doesn't inherit a stale "just checked it" time."""
    _last.pop(key, None)
