"""
Register someone so SafeGuard can say their name.

    py register_person.py "Peter"
    py register_person.py "Peter" --shots 15 --camera 1

This uses the exact same lightweight face model SafeGuard itself uses while running
(no TensorFlow), so whoever you register here is recognized the next time SafeGuard
sees them - no separate setup needed, and nothing to keep in sync by hand.
"""
import argparse
import importlib.util
import os
import sys
import time

import cv2
import numpy as np

from safeguard.config import load_config

HERE = os.path.dirname(os.path.abspath(__file__))

PROMPTS = ["Look straight at the camera", "Turn your head a little LEFT",
           "Turn your head a little RIGHT", "Tilt your head a little UP",
           "Tilt your head a little DOWN", "Look straight again"]


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_fr_project(project_dir):
    """Loads face_recognition_system's db.py/engine.py under isolated module names,
    exactly like SafeGuard's own faceid.py bridge does."""
    if project_dir not in sys.path:
        sys.path.insert(0, project_dir)
    fr_db = _load_module('db', os.path.join(project_dir, 'db.py'))
    fr_db.init()
    fr_engine = _load_module('engine', os.path.join(project_dir, 'engine.py'))
    return fr_db, fr_engine


def make_analyzer(fr_engine, backend):
    analyzer = fr_engine.FaceAnalyzer() if backend == 'deepface' else fr_engine.LiteFaceAnalyzer()
    print(f"Loading the face model ({analyzer.__class__.__name__})...")
    analyzer.warmup()
    return analyzer


def capture_samples(analyzer, name, shots, source):
    """Interactive webcam capture. Returns (samples, best_crop)."""
    cam = (cv2.VideoCapture(source, cv2.CAP_DSHOW) if os.name == 'nt' else cv2.VideoCapture(source))
    if not cam.isOpened():
        sys.exit(f"Cannot open camera {source!r}")
    samples, crop, best = [], None, 0
    status, box, last = "", None, 0.0
    win = "Register for SafeGuard - Q to cancel"
    try:
        while len(samples) < shots:
            ok, frame = cam.read()
            if not ok:
                sys.exit("Camera read failed.")
            if time.time() - last >= 0.5:
                faces = analyzer.analyze(frame, min_px=60)
                last = time.time()
                box = None
                if len(faces) == 1:
                    f = faces[0]
                    samples.append(f.emb)
                    box = f.box
                    area = f.box[2] * f.box[3]
                    if area > best:
                        x, y, w, h = f.box
                        best, crop = area, frame[y:y + h, x:x + w].copy()
                    status = "Got it"
                elif len(faces) > 1:
                    status = "Only one person in front of the camera, please"
                else:
                    status = "No face - come closer / more light"
            disp = frame.copy()
            if box:
                x, y, w, h = box
                cv2.rectangle(disp, (x, y), (x + w, y + h), (60, 200, 60), 2)
            prompt = PROMPTS[min(len(PROMPTS) - 1, len(samples) * len(PROMPTS) // shots)]
            cv2.putText(disp, f"{name}: {prompt}", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
            cv2.putText(disp, f"{len(samples)}/{shots}  {status}", (10, 60),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
            bar = int(disp.shape[1] * len(samples) / shots)
            cv2.rectangle(disp, (0, disp.shape[0] - 8), (bar, disp.shape[0]), (60, 200, 60), -1)
            cv2.imshow(win, disp)
            if (cv2.waitKey(1) & 0xFF) in (ord('q'), ord('Q'), 27):
                sys.exit("Cancelled - nothing saved.")
    finally:
        cam.release()
        cv2.destroyAllWindows()
    return samples, crop


def save_registration(fr_db, fr_engine, analyzer, name, samples, crop):
    """Creates (or reuses) the person and stores their samples under the model that's
    actually running - so Gallery.match() in the live bridge finds them."""
    if not samples:
        sys.exit("No usable face samples - nothing saved.")
    existing = fr_db.get_person(name)
    pid = existing["id"] if existing else fr_db.create_person(name)[0]
    for e in samples:
        fr_db.add_encoding(pid, e, 'safeguard-register', analyzer.model)
    person = fr_db.get_person(pid)
    if crop is not None and crop.size:
        fr_engine.save_snapshot(person["code"], crop)
    return person


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('name')
    p.add_argument('--shots', type=int, default=12)
    p.add_argument('--camera', default=None)
    p.add_argument('--config', default='config.json')
    args = p.parse_args()

    cfg = load_config(args.config)
    if not cfg.face_id.enabled:
        sys.exit("face_id.enabled is false in config.json - turn it on first.")
    project_dir = os.path.abspath(os.path.join(HERE, cfg.face_id.project_dir))
    if not os.path.exists(os.path.join(project_dir, 'db.py')):
        sys.exit(f"Can't find face_recognition_system at {project_dir}\n"
                  "Check face_id.project_dir in config.json.")

    fr_db, fr_engine = load_fr_project(project_dir)
    analyzer = make_analyzer(fr_engine, cfg.face_id.get('backend', 'opencv'))

    source = args.camera if args.camera is not None else cfg.camera.source
    source = int(source) if str(source).isdigit() else source
    print(f"Look at the camera, {args.name}. Follow the on-screen prompts (Q to cancel).")
    samples, crop = capture_samples(analyzer, args.name, args.shots, source)

    person = save_registration(fr_db, fr_engine, analyzer, args.name, samples, crop)
    print(f"\nRegistered '{person['name']}' ({person['code']}) with {len(samples)} "
          f"sample(s) under model '{analyzer.model}'.")
    print("Run SafeGuard now - it should say this name within a few seconds of seeing them.")


if __name__ == '__main__':
    main()
