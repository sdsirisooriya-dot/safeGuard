"""Measure accuracy on recorded videos - great for the project report.

Put videos in a folder; any file whose name contains "fall" is a real fall, everything
else (walking, sitting, lying on a bed, picking things up...) must NOT alarm.
Public datasets that work well: UR Fall Detection (URFD), Le2i / ImViA fall dataset.

    python tools/evaluate.py path/to/videos  [--backend mediapipe] [--config config.json]

Prints a table and saves evaluation.csv with: detected?, time to detection, false alarms.
"""
import argparse
import csv
import glob
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from safeguard.app import SafeGuard, parse_args, setup_logging   # noqa: E402
from safeguard.config import load_config                          # noqa: E402

VIDEO_EXT = ('.mp4', '.avi', '.mov', '.mkv')


def run_one(path, base_args, cfg_path):
    cfg = load_config(cfg_path)
    out_csv = os.path.join('eval_runs', os.path.splitext(os.path.basename(path))[0] + '.csv')
    if os.path.exists(out_csv):
        os.remove(out_csv)
    cfg['paths']['events_csv'] = out_csv
    cfg['paths']['incident_dir'] = 'eval_runs'
    cfg['recording']['post_seconds'] = 0
    cfg['telegram']['send_video'] = False
    if base_args.backend:
        cfg['model']['backend'] = base_args.backend
    args = parse_args(['--replay', '--headless', '--source', path, '--config', cfg_path or ''])
    SafeGuard(cfg, args).run()
    with open(out_csv, encoding='utf-8') as f:
        return [r for r in csv.DictReader(f)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('folder')
    p.add_argument('--config', default=None)
    p.add_argument('--backend', choices=['yolo', 'mediapipe'])
    a = p.parse_args()
    setup_logging('evaluation.log')
    vids = sorted(f for f in glob.glob(os.path.join(a.folder, '**', '*'), recursive=True)
                  if f.lower().endswith(VIDEO_EXT))
    if not vids:
        sys.exit("No videos found")
    os.makedirs('eval_runs', exist_ok=True)
    rows = []
    for v in vids:
        is_fall = 'fall' in os.path.basename(v).lower() and 'adl' not in os.path.basename(v).lower()
        ev = run_one(v, a, a.config)
        falls = [e for e in ev if e['event'] == 'FALL']
        rows.append({'video': os.path.basename(v), 'truth': 'fall' if is_fall else 'no fall',
                     'detected': bool(falls), 'fall_events': len(falls),
                     'sos': sum(e['event'] == 'SOS' for e in ev)})
        print(f"{rows[-1]['video']:40s} truth={rows[-1]['truth']:8s} detected={rows[-1]['detected']}")
    tp = sum(r['truth'] == 'fall' and r['detected'] for r in rows)
    fn = sum(r['truth'] == 'fall' and not r['detected'] for r in rows)
    fp = sum(r['truth'] != 'fall' and r['detected'] for r in rows)
    tn = sum(r['truth'] != 'fall' and not r['detected'] for r in rows)
    sens = tp / max(tp + fn, 1)
    spec = tn / max(tn + fp, 1)
    prec = tp / max(tp + fp, 1)
    f1 = 2 * prec * sens / max(prec + sens, 1e-9)
    print(f"\nTP {tp}  FN {fn}  FP {fp}  TN {tn}")
    print(f"Sensitivity (falls caught) {sens:.1%}   Specificity (no false alarm) {spec:.1%}   "
          f"Precision {prec:.1%}   F1 {f1:.2f}")
    with open('evaluation.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("Saved evaluation.csv")


if __name__ == '__main__':
    main()
