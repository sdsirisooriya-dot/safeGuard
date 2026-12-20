"""Voice, PC beeper, fall video clips, privacy filters and the incident log."""
import collections
import csv
import logging
import os
import queue
import threading
import time

import numpy as np

log = logging.getLogger('safeguard')


# ---------------------------------------------------------------- voice
class Voice:
    """Speaks in a background thread.

    v3/v4 reused ONE pyttsx3 engine from a background thread. On Windows that engine
    only talks the first time: every later runAndWait() returns silently, so
    "Are you okay?" was heard once and never again. Now every sentence is spoken by a
    fresh speech process (Windows' built-in System.Speech via PowerShell - no extra
    install), so it works every time. pyttsx3 / espeak / say are fallbacks.
    """
    def __init__(self, cfg):
        self.cfg = cfg
        self._q = queue.Queue(maxsize=1)     # never build a backlog of old sentences
        self.ok = True
        self.spoken = 0
        if cfg['enabled']:
            threading.Thread(target=self._run, name='voice', daemon=True).start()

    def say(self, text):
        if not self.cfg['enabled'] or not self.ok:
            return
        try:
            self._q.put_nowait(text)
        except queue.Full:
            pass

    # ---- engines ----
    def _speak_windows(self, text):
        import subprocess
        safe = text.replace("'", "''")
        rate = max(-10, min(10, int((self.cfg['rate'] - 170) / 10)))     # wpm -> SAPI -10..10
        cmd = ("Add-Type -AssemblyName System.Speech; "
               "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
               f"$s.Rate = {rate}; $s.Volume = 100; $s.Speak('{safe}')")
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', cmd],
                       timeout=60, check=True, capture_output=True,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def _speak_cli(self, text):
        import shutil
        import subprocess
        for exe, args in (('say', [text]), ('espeak-ng', [text]), ('espeak', [text])):
            if shutil.which(exe):
                subprocess.run([exe] + args, timeout=60, check=True, capture_output=True)
                return
        raise RuntimeError('no command-line speech tool')

    def _speak_pyttsx3(self, text):
        import pyttsx3
        engine = pyttsx3.init()              # fresh engine EVERY time (reuse = silent bug)
        engine.setProperty('rate', self.cfg['rate'])
        engine.say(text)
        engine.runAndWait()
        engine.stop()
        del engine

    def _engines(self):
        import sys
        if sys.platform == 'win32':
            return [self._speak_windows, self._speak_pyttsx3]
        return [self._speak_cli, self._speak_pyttsx3]

    def _run(self):
        engines = self._engines()
        while True:
            text = self._q.get()
            for i, speak in enumerate(list(engines)):
                try:
                    speak(text)
                    self.spoken += 1
                    if i:                          # remember the engine that works
                        engines.insert(0, engines.pop(i))
                    break
                except Exception as e:
                    log.debug("Voice engine %s failed: %s", speak.__name__, e)
            else:
                log.warning("Voice failed with every engine (on Windows check that PowerShell works)")
                time.sleep(5)


# ---------------------------------------------------------------- PC beeper
class Beeper:
    """Alarm sound from the PC itself. Used when the Arduino is missing, and also as a
    backup while it is disconnected."""
    def __init__(self):
        self._on = threading.Event()
        self._chirp = threading.Event()
        threading.Thread(target=self._run, name='beeper', daemon=True).start()

    def set(self, alarm, chirp=False):
        (self._on.set if alarm else self._on.clear)()
        (self._chirp.set if chirp and not alarm else self._chirp.clear)()

    @staticmethod
    def _beep(freq, ms):
        try:
            import winsound
            winsound.Beep(freq, ms)
        except Exception:
            print('\a', end='', flush=True)
            time.sleep(ms / 1000)

    def _run(self):
        while True:
            if self._on.is_set():
                self._beep(1800, 400)
                time.sleep(0.3)
            elif self._chirp.is_set():
                self._beep(1200, 120)
                time.sleep(1.9)
            else:
                time.sleep(0.1)


# ---------------------------------------------------------------- privacy
def blur_faces(img, people_kpts, conf_thr=0.3):
    """Pixelates the head of every person (keypoints 0-4 = nose, eyes, ears)."""
    out = img.copy()
    h, w = out.shape[:2]
    for kpts, conf in people_kpts:
        pts = [kpts[i] for i in range(5) if conf[i] >= conf_thr and kpts[i][0] > 0]
        if not pts:
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
        r = max(max(xs) - min(xs), max(ys) - min(ys), 20) * 1.3
        x1, y1 = int(max(cx - r, 0)), int(max(cy - r, 0))
        x2, y2 = int(min(cx + r, w)), int(min(cy + r, h))
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        import cv2
        roi = out[y1:y2, x1:x2]
        small = cv2.resize(roi, (6, 6), interpolation=cv2.INTER_LINEAR)
        out[y1:y2, x1:x2] = cv2.resize(small, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)
    return out


# Body only, on purpose: keypoints 0-4 (nose, left/right eye, left/right ear) are used
# internally for the fall/head-angle math in pose.py exactly as before, but are never
# drawn - no line or dot is put on anyone's face, here or in draw_people() in app.py.
SKELETON = [(5, 6), (5, 7), (7, 9), (6, 8), (8, 10), (5, 11), (6, 12), (11, 12),
            (11, 13), (13, 15), (12, 14), (14, 16)]
FACE_KPTS = 5   # keypoints 0-4 are the face; only 5-16 (shoulders down) ever get drawn


def draw_skeleton(shape, people_kpts, conf_thr=0.3):
    import cv2
    canvas = np.full(shape, 40, np.uint8)
    for kpts, conf in people_kpts:
        for a, b in SKELETON:
            if conf[a] >= conf_thr and conf[b] >= conf_thr:
                cv2.line(canvas, (int(kpts[a][0]), int(kpts[a][1])), (int(kpts[b][0]), int(kpts[b][1])),
                         (0, 255, 255), 3)
        for i in range(FACE_KPTS, 17):
            if conf[i] >= conf_thr:
                cv2.circle(canvas, (int(kpts[i][0]), int(kpts[i][1])), 4, (255, 255, 255), -1)
    return canvas


def privacy_filter(img, people_kpts, pcfg):
    if pcfg['skeleton_only']:
        return draw_skeleton(img.shape, people_kpts)
    if pcfg['blur_faces']:
        return blur_faces(img, people_kpts)
    return img


# ---------------------------------------------------------------- clip recorder
class ClipRecorder:
    """Keeps the last few seconds of video in memory. On an SOS it writes
    pre_seconds before + post_seconds after into an .mp4 that is sent to the caregiver."""
    def __init__(self, rcfg, out_dir):
        self.cfg = rcfg
        self.out_dir = out_dir
        self.buf = collections.deque(maxlen=int(rcfg['pre_seconds'] * rcfg['fps']))
        self._last_add = 0.0
        self._active = []                  # [(frames, end_time, path, callback)]

    def add(self, frame, now):
        if now - self._last_add < 1.0 / self.cfg['fps']:
            return
        self._last_add = now
        import cv2
        h, w = frame.shape[:2]
        tw = self.cfg['width']
        small = cv2.resize(frame, (tw, int(h * tw / w))) if w > tw else frame.copy()
        self.buf.append(small)
        for job in self._active:
            job[0].append(small)
        done = [j for j in self._active if now >= j[1]]
        self._active = [j for j in self._active if now < j[1]]
        for frames, _, path, cb in done:
            threading.Thread(target=self._write, args=(frames, path, cb), daemon=True).start()

    def capture(self, name, now, callback):
        """callback(path_or_None) is called once the clip file is written."""
        os.makedirs(self.out_dir, exist_ok=True)
        path = os.path.join(self.out_dir, f"{name}.mp4")
        self._active.append([list(self.buf), now + self.cfg['post_seconds'], path, callback])

    def flush(self):
        """Program is stopping: write any clip still collecting its 'after' frames."""
        jobs, self._active = self._active, []
        threads = [threading.Thread(target=self._write, args=(f, p, cb)) for f, _, p, cb in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

    def _write(self, frames, path, cb):
        import cv2
        if not frames:
            cb(None)
            return
        h, w = frames[0].shape[:2]
        for fourcc in ('avc1', 'mp4v'):            # avc1 (H.264) plays inline in Telegram
            vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*fourcc), self.cfg['fps'], (w, h))
            if vw.isOpened():
                for f in frames:
                    vw.write(f)
                vw.release()
                if os.path.exists(path) and os.path.getsize(path) > 1000:
                    log.info("Saved fall clip %s (%d frames, %s)", path, len(frames), fourcc)
                    cb(path)
                    return
        log.warning("Could not write video clip")
        cb(None)


# ---------------------------------------------------------------- incident log
class EventLog:
    FIELDS = ['time', 'event', 'person', 'detail']

    def __init__(self, path):
        self.path = path
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.recent = collections.deque(maxlen=50)

    def add(self, event, person='', detail=''):
        row = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'event': event,
               'person': person, 'detail': detail}
        self.recent.appendleft(row)
        new = not os.path.exists(self.path)
        try:
            with open(self.path, 'a', newline='', encoding='utf-8') as f:
                w = csv.DictWriter(f, fieldnames=self.FIELDS)
                if new:
                    w.writeheader()
                w.writerow(row)
        except OSError as e:
            log.warning("Could not write %s: %s", self.path, e)
