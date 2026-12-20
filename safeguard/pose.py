"""Single-frame pose analysis: is this body lying down? is a hand raised?

Works on 17 COCO keypoints (YOLOv8-pose order). The MediaPipe backend converts
its 33 landmarks to the same layout, so this file does not care which model ran.
"""
import math

NOSE, L_EYE, R_EYE, L_EAR, R_EAR = 0, 1, 2, 3, 4
L_SHOULDER, R_SHOULDER = 5, 6
L_ELBOW, R_ELBOW = 7, 8
L_WRIST, R_WRIST = 9, 10
L_HIP, R_HIP = 11, 12
L_KNEE, R_KNEE = 13, 14
L_ANKLE, R_ANKLE = 15, 16

HEAD_POINTS = (NOSE, L_EYE, R_EYE, L_EAR, R_EAR)
BODY_POINTS = HEAD_POINTS + (L_SHOULDER, R_SHOULDER, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANKLE, R_ANKLE)


def _ok(kpts, conf, i, thr):
    return conf[i] >= thr and not (kpts[i][0] == 0 and kpts[i][1] == 0)


def mid_point(kpts, conf, a, b, thr):
    pts = [kpts[i] for i in (a, b) if _ok(kpts, conf, i, thr)]
    if not pts:
        return None
    return (sum(float(p[0]) for p in pts) / len(pts), sum(float(p[1]) for p in pts) / len(pts))


def angle_from_horizontal(p1, p2):
    return math.degrees(math.atan2(abs(p1[1] - p2[1]), abs(p1[0] - p2[0])))


def angle_3pt(a, b, c):
    """The angle at vertex b, between rays b->a and b->c, in degrees (0..180). Used for
    knee flexion (hip, knee, ankle): close to 180 = the leg is straight (standing,
    walking), well under that = bent (sitting, crouching). None if a or c sits right on
    top of b (can't tell a direction)."""
    v1 = (a[0] - b[0], a[1] - b[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 < 1e-6 or n2 < 1e-6:
        return None
    cosang = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosang))))


def point_in_polygon(x, y, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-9) + x1:
            inside = not inside
    return inside


def zone_points(z):
    """A zone is either the old bare shape - a plain list of [x,y] points - or the newer
    {"name": ..., "points": [...]} shape that also carries a name (see --zones). Either
    way, this returns just the points, so callers never need to care which one they got."""
    return z.get('points', []) if isinstance(z, dict) else z


def zone_name(z):
    """The zone's name, or None if it's the old bare shape, or was never given one."""
    return z.get('name') if isinstance(z, dict) else None


def in_ignore_zone(x, y, frame_w, frame_h, zones):
    """zones are stored in 0..1 coordinates so they survive a resolution change."""
    if not zones:
        return False
    nx, ny = x / max(frame_w, 1), y / max(frame_h, 1)
    return any(len(zone_points(z)) >= 3 and point_in_polygon(nx, ny, zone_points(z)) for z in zones)


def area_at(x, y, frame_w, frame_h, zones, default='General area'):
    """Which named area (zone) a point falls in, for behaviour/presence tracking - e.g.
    "Desk", "Bed". Anywhere outside a zone, or inside one that was never given a name,
    is just `default` ("General area"), so naming zones is optional and a person is
    always "somewhere"."""
    if zones:
        nx, ny = x / max(frame_w, 1), y / max(frame_h, 1)
        for z in zones:
            pts = zone_points(z)
            if len(pts) >= 3 and point_in_polygon(nx, ny, pts):
                return zone_name(z) or default
    return default


def analyze_pose(kpts, conf, box, d):
    """d = cfg.detection. Returns a dict or None if nothing usable is visible.

    Several cues must AGREE before we call it a fall:
      * torso flat AND legs not vertical AND body not tall, or
      * full body clearly wider than tall (and torso not upright), or
      * hips not visible: the head is BESIDE the shoulders instead of above them.
    Arms are NEVER used for the fall decision: stretching, yawning or holding the
    arms out makes the person box very wide, which used to look like lying down.
    A head clearly above the shoulders vetoes a fall whatever else the cues say.
    """
    thr = d['min_kpt_conf']
    shoulder = mid_point(kpts, conf, L_SHOULDER, R_SHOULDER, thr)
    hip = mid_point(kpts, conf, L_HIP, R_HIP, thr)
    knee = mid_point(kpts, conf, L_KNEE, R_KNEE, thr)
    ankle = mid_point(kpts, conf, L_ANKLE, R_ANKLE, thr)
    lower = ankle if ankle is not None else knee

    torso_angle = angle_from_horizontal(shoulder, hip) if shoulder and hip else None
    leg_angle = angle_from_horizontal(hip, lower) if hip and lower else None

    pts = [kpts[i] for i in BODY_POINTS if _ok(kpts, conf, i, d['spread_kpt_conf'])]
    if len(pts) < 4:      # retry with weak points before falling back to the box (box includes arms)
        pts = [kpts[i] for i in BODY_POINTS if _ok(kpts, conf, i, 0.1)]
    box_only = len(pts) < 4
    if not box_only:
        xs, ys = [float(q[0]) for q in pts], [float(q[1]) for q in pts]
        spread_w, spread_h = max(xs) - min(xs), max(ys) - min(ys)
        cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    elif box is not None:
        spread_w, spread_h = float(box[2] - box[0]), float(box[3] - box[1])
        cx, cy = float(box[0] + box[2]) / 2, float(box[1] + box[3]) / 2
    else:
        return None
    ratio = spread_w / max(spread_h, 1.0)

    head_seen = any(_ok(kpts, conf, i, d['spread_kpt_conf']) for i in HEAD_POINTS)
    upper_visible = shoulder is not None or head_seen
    full_body = hip is not None and lower is not None and upper_visible

    # Where is the head relative to the shoulders? Upright: above them. Lying: beside them.
    head_pts = [kpts[i] for i in HEAD_POINTS if _ok(kpts, conf, i, d['spread_kpt_conf'])]
    head = (sum(float(p[0]) for p in head_pts) / len(head_pts),
            sum(float(p[1]) for p in head_pts) / len(head_pts)) if head_pts else None
    head_angle = angle_from_horizontal(shoulder, head) if head and shoulder else None
    head_up = (head_angle is not None and head[1] < shoulder[1] and head_angle > d['head_up_angle'])

    legs_flat = leg_angle is None or leg_angle < d['leg_fall_angle']
    if torso_angle is not None:
        ratio_ok = ratio > (0.9 if leg_angle is not None else 1.1)
        torso_low = torso_angle < d['torso_fall_angle']
        wide = full_body and ratio > d['wide_ratio'] and torso_angle < 65
        is_fallen = (torso_low and legs_flat and ratio_ok) or (wide and legs_flat)
    elif head_angle is not None:
        # Only head + shoulders visible (close webcam, desk, blanket over the legs).
        # The old rule used width/height here, but a head-and-shoulders view is ALWAYS
        # wider than tall, so stretching in front of the camera looked like a fall.
        is_fallen = head_angle < d['head_side_angle']
    elif _ok(kpts, conf, L_SHOULDER, thr) and _ok(kpts, conf, R_SHOULDER, thr):
        # Only the shoulders are reliable: level shoulders = upright, stacked = on the side
        is_fallen = angle_from_horizontal(kpts[L_SHOULDER], kpts[R_SHOULDER]) > 60
    elif box_only:
        # Hardly any keypoints. If arms are visible the box is stretched by them, so
        # it says nothing about the body; otherwise only a VERY flat box counts.
        arms_seen = any(_ok(kpts, conf, i, 0.1) for i in (L_ELBOW, R_ELBOW, L_WRIST, R_WRIST))
        is_fallen = not arms_seen and ratio > d['box_only_ratio']
    else:
        is_fallen = False

    if head_up and (torso_angle is None or torso_angle > 45):
        is_fallen = False                 # head clearly above the shoulders = not lying down

    # Hip height is the best "how low is the body" signal; fall back to the centre
    level_y = hip[1] if hip is not None else cy

    ref = shoulder if shoulder is not None else (cx, cy if box is None else float(box[1]))
    body_size = max(spread_h, spread_w, 1.0)

    # "I'm OK" = an arm clearly lifted above THAT ARM'S OWN shoulder (not a full overhead
    # reach to the top of the head - elders, and anyone with limited shoulder mobility,
    # often can't straighten an arm all the way up, which used to mean the gesture simply
    # never registered for them). Compared against each wrist's SAME-SIDE shoulder
    # specifically, not the midpoint of both: for someone lying on their side the two
    # shoulders sit at very different heights in the image, and an average of both means
    # nothing for a sideways body - it's the shoulder actually under that arm that matters.
    # Falls back to the midpoint shoulder if that one side isn't visible.
    #
    # Deliberately a looser confidence bar than min_kpt_conf: this is someone actively
    # trying to confirm they're okay, so missing a real raised hand (false negative,
    # leaves them stuck in the countdown/alarm) is worse than the odd extra frame of
    # "raised" from a slightly noisy wrist keypoint - fall_logic's hand-hold window
    # still has to see this True for a real share of a whole window before it counts,
    # so one noisy frame alone was never enough to confirm anyway.
    hand_thr = d.get('hand_kpt_conf', d['spread_kpt_conf'])
    margin = max(0.15 * body_size, 12)
    hand_raised = False
    for w, e, own_shoulder in ((L_WRIST, L_ELBOW, L_SHOULDER), (R_WRIST, R_ELBOW, R_SHOULDER)):
        if not _ok(kpts, conf, w, hand_thr):
            continue
        ref_shoulder = kpts[own_shoulder] if _ok(kpts, conf, own_shoulder, thr) else shoulder
        if ref_shoulder is None or kpts[w][1] >= ref_shoulder[1] - margin:
            continue
        if _ok(kpts, conf, e, hand_thr) and kpts[e][1] > ref_shoulder[1] - 0.05 * body_size:
            continue                      # elbow still low -> not a deliberate arm raise
        hand_raised = True

    return {'label_pos': ref, 'torso_angle': torso_angle, 'leg_angle': leg_angle,
            'ratio': ratio, 'head_angle': head_angle, 'hip_seen': hip is not None, 'cx': cx, 'cy': cy, 'level_y': level_y,
            'height': spread_h, 'size': body_size, 'upright': (torso_angle or 0) > 60 and ratio < 0.8,
            'is_fallen': bool(is_fallen), 'hand_raised': bool(hand_raised)}
