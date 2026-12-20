"""
Who was where, doing what, and for how long - a plain-text summary of behavior.db
(safeguard/behavior_db.py, fed by safeguard/behavior.py while SafeGuard runs).

  python behavior_report.py                 everyone behavior.db has ever seen
  python behavior_report.py --person Peter   just one person (their name, or a
                                              tracker id like 1004, for someone face
                                              ID never put a name to)

This is a straight read of whatever SafeGuard already logged - it doesn't need the
camera, Arduino or any of SafeGuard's other pieces, and it's safe to run while SafeGuard
itself is running too (sqlite3's WAL mode lets the two read/write it at the same time
without stepping on each other).
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from safeguard.config import load_config   # noqa: E402
from safeguard import behavior_db as bdb   # noqa: E402


def fmt_duration(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def _print_breakdown(title, rows, key_name):
    if not rows:
        return
    print(f"  Time per {title}:")
    for r in sorted(rows, key=lambda r: -r['total_seconds']):
        visits = f"{r['visits']} visit{'s' if r['visits'] != 1 else ''}"
        print(f"    {r[key_name]:<22} {fmt_duration(r['total_seconds']):>10}   "
              f"({visits}, avg {fmt_duration(r['avg_seconds'])})")


def show_person(path, person_key, label, now):
    print(f"\n{label}")
    print("-" * len(label))
    cur = bdb.current_area(path, person_key)
    if cur:
        area, activity, since = cur
        print(f"  Right now: {area} - {activity} (for {fmt_duration(now - since)})")
    else:
        print("  Not seen right now.")
    _print_breakdown('area', bdb.area_stats(path, person_key, now=now), 'area')
    _print_breakdown('activity', bdb.activity_stats(path, person_key, now=now), 'activity')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', default='config.json')
    p.add_argument('--person', help="just one person (name, or a tracker id)")
    args = p.parse_args()

    cfg = load_config(args.config)
    path = cfg.paths.behavior_db
    if not os.path.exists(path):
        print(f"No {path} yet - either behavior.enabled is false in {args.config}, or "
              f"SafeGuard hasn't run (with someone in view) since this feature was added.")
        return

    now = time.time()
    people = bdb.people(path)
    if args.person:
        people = [pp for pp in people
                  if str(pp['person_key']) == args.person or pp['person_label'] == args.person]
        if not people:
            print(f"No behaviour data for '{args.person}' yet.")
            return
    elif not people:
        print("No behaviour data logged yet.")
        return

    for pp in people:
        show_person(path, pp['person_key'], pp['person_label'], now)


if __name__ == '__main__':
    main()
