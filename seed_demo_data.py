"""One-off helper to pre-load behavior.db with made-up history - for a demo or
presentation, or to backfill a stretch of time SafeGuard wasn't actually running for.
This is NOT used by SafeGuard itself and never runs automatically; you run it by hand,
whenever you want to add rows.

Edit the DEMO_EPISODES list below, then run:

    py -3.11 seed_demo_data.py

Each entry is (person, area, activity, start, end):
  - person:    whatever name you want it filed under. Doesn't need to be a name face ID
               actually knows - menu 8 / behavior_report.py will show it the same either
               way, under whatever you typed here.
  - area:      a zone name you've already set up with --zones (e.g. "Desk", "Bed"), or
               just "General area" if you don't care which zone.
  - activity:  anything you like - behavior.py's own labels if you want it to look exactly
               like real output ("standing", "sitting (reading)", "walking (phone)",
               "lying", "bending"), or your own words, since this column is just text.
  - start/end: "YYYY-MM-DD HH:MM" (24-hour, your PC's local time).

Give EVERY entry both a start and an end, so it reads as something that already happened -
EXCEPT the one entry (at most, per person) that you want the report to show as "happening
right now": leave its end as None for that one only. Two open (end=None) rows for the
same person confuses "how long have they been there" math, so this script warns if it
sees that.

Safe to run more than once - it only ever ADDS rows, so running it twice duplicates
whatever's listed below. To clear old/demo data first, see the README (section 12) or
just ask - the short version is deleting behavior.db and letting SafeGuard recreate it,
or an SQL DELETE in DB Browser for SQLite if you want to keep some of it.
"""
import os
import sys
import time
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from safeguard.config import load_config   # noqa: E402
from safeguard import behavior_db as bdb   # noqa: E402

# ---------------------------------------------------------------------------
# EDIT THIS LIST - one tuple per stretch of time. A few examples to replace:
DEMO_EPISODES = [
    # (person,  area,     activity,             start,               end)
    ("Peter",  "Desk",   "sitting (reading)", "2026-11-28 08:30", "2026-11-28 09:15"),
    ("Peter",  "Desk",   "standing",          "2026-11-28 09:15", "2026-11-28 09:20"),
    ("Peter",  "Bed",    "lying",             "2026-11-28 22:00", "2026-11-29 07:00"),
    ("Alex",   "Desk",   "sitting",           "2026-11-28 08:35", "2026-11-28 09:10"),
]
# ---------------------------------------------------------------------------


def _ts(s):
    return None if s is None else time.mktime(datetime.strptime(s, "%Y-%m-%d %H:%M").timetuple())


def main():
    cfg = load_config('config.json')
    path = cfg.paths.behavior_db

    open_counts = Counter(person for person, _, _, _, end in DEMO_EPISODES if end is None)
    for person, n in open_counts.items():
        if n > 1:
            print(f"Warning: {person} has {n} entries with no end time - only leave ONE "
                  f"open per person (the one you want to show as 'happening right now'), "
                  f"or the time-per-area math will double-count. Continuing anyway.")

    bdb.init(path)
    with bdb._tx(path) as conn:
        for person, area, activity, start, end in DEMO_EPISODES:
            conn.execute(
                "INSERT INTO episodes (person_key, person_label, area, activity, "
                "start_ts, end_ts, camera_name) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (person, person, area, activity, _ts(start), _ts(end), 'demo'))

    people = sorted({person for person, *_ in DEMO_EPISODES})
    print(f"Added {len(DEMO_EPISODES)} row(s) to {path}, for: {', '.join(people)}")
    print("Check it with:  py -3.11 behavior_report.py" +
          (f'  --person "{people[0]}"' if len(people) == 1 else ""))


if __name__ == '__main__':
    main()
