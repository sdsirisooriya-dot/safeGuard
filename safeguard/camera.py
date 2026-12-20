"""Camera reader. For live cameras a background thread always keeps only the NEWEST
frame, so slow AI inference never makes the picture lag seconds behind reality
(OpenCV's own buffer otherwise delivers stale frames). Video files are read in order."""
import logging
import threading
import time

log = logging.getLogger('safeguard')


def _open(source, width, height):
    import cv2
    src = int(source) if str(source).isdigit() else source
    if isinstance(src, int):
        import sys
        cap = cv2.VideoCapture(src, cv2.CAP_DSHOW) if sys.platform == 'win32' else cv2.VideoCapture(src)
        if not cap.isOpened():
            cap = cv2.VideoCapture(src)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    else:
        cap = cv2.VideoCapture(src)
    return cap if cap.isOpened() else None


class LiveCamera:
    def __init__(self, ccfg):
        self.cfg = ccfg
        self._frame = None
        self._seq = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.ok = False
        self.cap = _open(ccfg['source'], ccfg['width'], ccfg['height'])
        if self.cap is None:
            raise RuntimeError(f"Could not open camera {ccfg['source']}")
        self.ok = True
        self._t = threading.Thread(target=self._run, name='camera', daemon=True)
        self._t.start()

    def _run(self):
        fails = 0
        while not self._stop.is_set():
            ret, frame = self.cap.read()
            if not ret:
                fails += 1
                time.sleep(0.03)
                if fails > 60:
                    log.error("Camera lost - reopening...")
                    self.ok = False
                    self.cap.release()
                    while not self._stop.is_set():
                        time.sleep(2)
                        self.cap = _open(self.cfg['source'], self.cfg['width'], self.cfg['height'])
                        if self.cap is not None:
                            log.info("Camera is back")
                            self.ok = True
                            break
                    fails = 0
                continue
            fails = 0
            with self._lock:
                self._frame, self._seq = frame, self._seq + 1

    def read(self, last_seq, timeout=2.0):
        """Waits for a frame newer than last_seq. Returns (frame, seq, now) or (None, last_seq, now)."""
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                if self._seq != last_seq and self._frame is not None:
                    return self._frame, self._seq, time.time()
            time.sleep(0.003)
        return None, last_seq, time.time()

    def release(self):
        self._stop.set()
        self._t.join(timeout=2)
        if self.cap is not None:
            self.cap.release()


class FileCamera:
    """Replays a video with its own clock (frame number / fps), so timers behave exactly
    as in real life even when processing is slower or faster than real time."""
    def __init__(self, path):
        import cv2
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise RuntimeError(f"Could not open video {path}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 25.0
        self.frames = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.ok = True

    def read(self, last_seq, timeout=None):
        ret, frame = self.cap.read()
        if not ret:
            return None, -1, last_seq / self.fps
        seq = last_seq + 1
        return frame, seq, seq / self.fps

    def release(self):
        self.cap.release()
