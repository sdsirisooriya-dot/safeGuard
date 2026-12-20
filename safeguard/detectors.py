"""Pose models. Every backend returns the same thing: a list of Detection with 17 COCO
keypoints, so the fall logic never knows (or cares) which model produced them."""
import logging
import os
from dataclasses import dataclass

import numpy as np

log = logging.getLogger('safeguard')


@dataclass
class Detection:
    track_id: object      # int from the tracker, or None
    kpts: np.ndarray      # (17, 2) pixels
    conf: np.ndarray      # (17,)
    box: np.ndarray       # x1, y1, x2, y2
    score: float


class YoloDetector:
    name = 'YOLOv8-pose'

    def __init__(self, mcfg):
        from ultralytics import YOLO
        self.cfg = mcfg
        path = mcfg['yolo_path']
        if not os.path.exists(path):
            log.warning("%s not found next to the script - ultralytics will try to download it", path)
        self.model = YOLO(path)
        self.device, self.half = self._pick_device(mcfg['device'])
        self.name = f"YOLO {os.path.basename(path)} on {self.device}"
        log.info("Pose model: %s", self.name)

    @staticmethod
    def _pick_device(dev):
        try:
            import torch
            if dev == 'auto':
                if torch.cuda.is_available():
                    return 0, True                     # NVIDIA GPU + half precision = ~3x faster
                if getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available():
                    return 'mps', False
                return 'cpu', False
            return dev, dev not in ('cpu', 'mps')
        except Exception:
            return 'cpu', False

    def reset(self):
        self.model.predictor = None                    # new visit -> fresh tracker ids

    def close(self):
        pass

    def detect(self, frame, now):
        r = self.model.track(frame, persist=True, conf=self.cfg['detect_conf'], imgsz=self.cfg['imgsz'],
                             device=self.device, half=self.half, verbose=False,
                             tracker='bytetrack.yaml')[0]
        if r.boxes is None or len(r.boxes) == 0 or r.keypoints is None:
            return []
        xy = r.keypoints.xy.cpu().numpy()
        kc = r.keypoints.conf.cpu().numpy() if r.keypoints.conf is not None else np.ones(xy.shape[:2])
        boxes = r.boxes.xyxy.cpu().numpy()
        scores = r.boxes.conf.cpu().numpy()
        ids = (r.boxes.id.int().cpu().tolist()
               if r.boxes.id is not None and len(r.boxes.id) == len(boxes) else [None] * len(boxes))
        return [Detection(i, k, c, b, float(s)) for i, k, c, b, s in zip(ids, xy, kc, boxes, scores)]


# MediaPipe's 33 landmarks -> COCO 17
MP_TO_COCO = [0, 2, 5, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28]


class MediaPipeDetector:
    name = 'MediaPipe pose'

    def __init__(self, mcfg):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        self.mp = mp
        path = mcfg['mediapipe_path']
        if not os.path.exists(path):
            raise FileNotFoundError(f"{path} not found (download pose_landmarker_heavy.task)")
        opts = vision.PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=path),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=int(mcfg['mediapipe_max_people']),
            min_pose_detection_confidence=0.5, min_tracking_confidence=0.5)
        self._opts = opts
        self._vision = vision
        self.lm = vision.PoseLandmarker.create_from_options(opts)
        self._last_ts = -1
        self.name = f"MediaPipe {os.path.basename(path)}"
        log.info("Pose model: %s (ids come from SafeGuard's own matcher)", self.name)

    def reset(self):
        pass

    def close(self):
        try:
            self.lm.close()
        except Exception:
            pass

    def detect(self, frame, now):
        import cv2
        h, w = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        ts = max(int(now * 1000), self._last_ts + 1)        # must strictly increase
        self._last_ts = ts
        res = self.lm.detect_for_video(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb), ts)
        out = []
        for lms in res.pose_landmarks or []:
            pts = np.array([[lms[i].x * w, lms[i].y * h] for i in MP_TO_COCO], dtype=np.float32)
            conf = np.array([min(getattr(lms[i], 'visibility', 1.0) or 0.0,
                                 getattr(lms[i], 'presence', 1.0) or 1.0) for i in MP_TO_COCO], dtype=np.float32)
            inside = (pts[:, 0] >= 0) & (pts[:, 0] < w) & (pts[:, 1] >= 0) & (pts[:, 1] < h)
            conf = np.where(inside, conf, 0.0)
            vis = pts[conf > 0.3] if (conf > 0.3).sum() >= 3 else pts
            box = np.array([vis[:, 0].min(), vis[:, 1].min(), vis[:, 0].max(), vis[:, 1].max()])
            box = np.clip(box, 0, [w, h, w, h])
            out.append(Detection(None, pts, conf, box, float(np.mean(conf))))
        return out


def make_detector(mcfg):
    try:
        if mcfg['backend'] == 'mediapipe':
            return MediaPipeDetector(mcfg)
        return YoloDetector(mcfg)
    except ImportError as e:
        pkg = 'mediapipe' if mcfg['backend'] == 'mediapipe' else 'ultralytics'
        raise SystemExit(f"Missing package ({e}). Run:  pip install {pkg}") from e
