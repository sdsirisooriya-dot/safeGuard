"""Who was where, doing what, and for how long.

One SQLite file (paths.behavior_db, "behavior.db" by default) - separate from, and never
touching, that other project's own faces.db. Fed by safeguard/behavior.py (activity:
standing/sitting/walking/lying/bending, optionally "sitting (reading)" etc from
safeguard/object_assist.py) and safeguard/pose.py's area_at() (which named zone - see
--zones - a person is in, "General area" otherwise), both wired into app.py's main loop.

One table, `episodes`: each row is one unbroken stretch of time a person spent in one
area doing one activity. A new row starts whenever either changes (or the person is seen
for the first time); the row before it gets its end_ts filled in. That single shape
answers every question this feature was asked for:
  - which area is <person> in right now?        -> their one row with end_ts IS NULL
  - how long does <person> spend in <area>?      -> sum/average duration GROUP BY area
  - how long do they spend reading?              -> sum/average duration GROUP BY activity
  - reading, specifically at the Desk?            -> GROUP BY (area, activity)

person_key is whatever the caller already uses to identify someone - the pinned face-ID
name once known, otherwise the pose tracker's own id (entirely the caller's choice, see
app.py) - so the average-time-per-area stats are only as durable as that key is.
rekey() moves an still-open row from one key to another, for the common case of "this
was tracker id 7, and face ID just worked out they're actually Peter".
"""
import logging
import sqlite3
import time
from contextlib import contextmanager

log = logging.getLogger('safeguard')

# (path, person_key) -> (area, activity) of the episode record() last actually wrote.
# record() used to open a fresh SQLite connection and run a SELECT on EVERY call - i.e.
# every single video frame, for every person on screen - just to find out nothing had
# changed since last time. On a low-end PC that per-frame connect/select/close was enough
# overhead, multiplied by every tracked person, to visibly slow the whole camera loop down
# (and with it, how quickly a raised hand gets noticed). This cache makes the "nothing
# changed" case a plain dict lookup instead - the database is only touched when something
# actually needs writing, exactly as the docstring below already promised.
_last_written = {}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    person_key   TEXT    NOT NULL,
    person_label TEXT    NOT NULL,
    area         TEXT    NOT NULL,
    activity     TEXT    NOT NULL,
    start_ts     REAL    NOT NULL,
    end_ts       REAL,                -- NULL = still going on right now
    camera_name  TEXT
);
CREATE INDEX IF NOT EXISTS idx_episodes_person ON episodes(person_key, start_ts);
CREATE INDEX IF NOT EXISTS idx_episodes_open   ON episodes(person_key, end_ts);
"""


def _connect(path):
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def _tx(path):
    conn = _connect(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def _read(path):
    conn = _connect(path)
    try:
        yield conn
    finally:
        conn.close()


def init(path):
    """Creates behavior.db (and its one table) if it doesn't already exist. Safe to call
    every time SafeGuard starts."""
    with _tx(path) as conn:
        conn.executescript(_SCHEMA)


def _open_episode(conn, person_key):
    return conn.execute(
        "SELECT * FROM episodes WHERE person_key = ? AND end_ts IS NULL "
        "ORDER BY start_ts DESC LIMIT 1", (person_key,)).fetchone()


def record(path, person_key, person_label, area, activity, now, camera_name=None):
    """Called once per visible person per frame (behavior.py already throttles/smooths
    the activity itself - this just needs to know the CURRENT best answer each time).
    A cheap no-op if nothing has changed since the last call for this person (a plain dict
    lookup, no database connection at all); otherwise closes their old episode and opens a
    new one. Never raises - a database hiccup should never be the thing that takes
    SafeGuard's fall detection down with it."""
    cache_key = (path, person_key)
    if _last_written.get(cache_key) == (area, activity):
        return                                           # still the same thing - nothing to log
    try:
        with _tx(path) as conn:
            cur = _open_episode(conn, person_key)
            if cur and cur['area'] == area and cur['activity'] == activity:
                _last_written[cache_key] = (area, activity)
                return                                  # still the same thing - nothing to log
            if cur:
                conn.execute("UPDATE episodes SET end_ts = ? WHERE id = ?", (now, cur['id']))
            conn.execute(
                "INSERT INTO episodes (person_key, person_label, area, activity, start_ts, "
                "end_ts, camera_name) VALUES (?, ?, ?, ?, ?, NULL, ?)",
                (person_key, person_label, area, activity, now, camera_name))
        _last_written[cache_key] = (area, activity)
    except Exception as e:
        log.debug("behavior_db.record failed (continuing without it): %s", e)


def close(path, person_key, now):
    """Called when a person is no longer seen (left the room / tracker lost them) - ends
    their open episode, if any, so it doesn't look like they're still there forever."""
    _last_written.pop((path, person_key), None)   # next record() for this key must hit the
                                                    # database again, even if area/activity
                                                    # happen to match what was last written -
                                                    # that episode is now closed, so it has to
                                                    # open a genuinely new one, not skip it
    try:
        with _tx(path) as conn:
            cur = _open_episode(conn, person_key)
            if cur:
                conn.execute("UPDATE episodes SET end_ts = ? WHERE id = ?", (now, cur['id']))
    except Exception as e:
        log.debug("behavior_db.close failed (continuing without it): %s", e)


def close_all(path, now):
    """Called once when SafeGuard exits - ends every still-open episode, so a crash or a
    plain Ctrl+C doesn't leave rows that claim someone is still in the room days later."""
    for key in [k for k in _last_written if k[0] == path]:
        _last_written.pop(key, None)
    try:
        with _tx(path) as conn:
            conn.execute("UPDATE episodes SET end_ts = ? WHERE end_ts IS NULL", (now,))
    except Exception as e:
        log.debug("behavior_db.close_all failed: %s", e)


def rekey(path, old_key, new_key, new_label, now=None):
    """Face ID just worked out that tracker id `old_key` is actually `new_label` - moves
    their currently open episode (if any) to the new, stable key/label so area-time
    already racked up this visit isn't lost. Past, already-closed episodes stay under the
    old key: this never rewrites history, it just stops losing the CURRENT one."""
    if (path, old_key) in _last_written:
        _last_written[(path, new_key)] = _last_written.pop((path, old_key))
    try:
        with _tx(path) as conn:
            cur = _open_episode(conn, old_key)
            if cur:
                conn.execute("UPDATE episodes SET person_key = ?, person_label = ? WHERE id = ?",
                             (new_key, new_label, cur['id']))
    except Exception as e:
        log.debug("behavior_db.rekey failed: %s", e)


def current_area(path, person_key):
    """(area, activity, since_ts) for this person's open episode, or None if they don't
    have one right now (not currently seen)."""
    with _read(path) as conn:
        cur = _open_episode(conn, person_key)
        return (cur['area'], cur['activity'], cur['start_ts']) if cur else None


def _duration_rows(conn, person_key, group_col, now, area=None):
    sql = (f"SELECT {group_col} AS k, COUNT(*) AS n, "
           f"SUM(COALESCE(end_ts, ?) - start_ts) AS total FROM episodes WHERE person_key = ?")
    args = [now, person_key]
    if area is not None:
        sql += " AND area = ?"
        args.append(area)
    sql += f" GROUP BY {group_col}"
    return conn.execute(sql, args).fetchall()


def area_stats(path, person_key, now=None):
    """Per area: how many separate visits, total time, and average time per visit - for
    one person, across everything behavior.db has ever logged for them (including time
    still accruing on whichever episode is open right now)."""
    now = time.time() if now is None else now
    with _read(path) as conn:
        rows = _duration_rows(conn, person_key, 'area', now)
    return [{'area': r['k'], 'visits': r['n'], 'total_seconds': r['total'],
             'avg_seconds': r['total'] / r['n']} for r in rows]


def activity_stats(path, person_key, area=None, now=None):
    """Same idea as area_stats(), grouped by activity instead (optionally narrowed to one
    area) - e.g. "how long do they spend reading", or "...reading, just at the Desk"."""
    now = time.time() if now is None else now
    with _read(path) as conn:
        rows = _duration_rows(conn, person_key, 'activity', now, area=area)
    return [{'activity': r['k'], 'visits': r['n'], 'total_seconds': r['total'],
             'avg_seconds': r['total'] / r['n']} for r in rows]


def people(path):
    """Every (person_key, person_label) behavior.db has ever seen, most recently active
    first - a simple "who do we have data on" listing."""
    with _read(path) as conn:
        rows = conn.execute(
            "SELECT person_key, person_label, MAX(start_ts) AS last_seen FROM episodes "
            "GROUP BY person_key ORDER BY last_seen DESC").fetchall()
    return [{'person_key': r['person_key'], 'person_label': r['person_label'],
             'last_seen': r['last_seen']} for r in rows]
