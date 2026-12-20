"""Unit tests for safeguard/behavior_db.py - the per-person, per-area/activity SQLite log.
Run:  python -m unittest discover tests -v
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))

from safeguard import behavior_db as bdb      # noqa: E402


class BehaviorDbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, 'behavior.db')
        bdb.init(self.path)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _episode_count(self, person_key):
        with bdb._read(self.path) as conn:
            return conn.execute("SELECT COUNT(*) FROM episodes WHERE person_key = ?",
                                 (person_key,)).fetchone()[0]

    # ---------------------------------------------------------------- record / current_area
    def test_first_record_opens_an_episode(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 100.0)
        self.assertEqual(bdb.current_area(self.path, 'p1'), ('Desk', 'sitting', 100.0))
        self.assertEqual(self._episode_count('p1'), 1)

    def test_recording_the_same_thing_again_is_a_noop(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 100.0)
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 105.0)
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 110.0)
        self.assertEqual(self._episode_count('p1'), 1)
        self.assertEqual(bdb.current_area(self.path, 'p1'), ('Desk', 'sitting', 100.0))

    def test_area_change_closes_the_old_episode_and_opens_a_new_one(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 100.0)
        bdb.record(self.path, 'p1', 'Someone', 'Bed', 'lying', 160.0)
        self.assertEqual(self._episode_count('p1'), 2)
        self.assertEqual(bdb.current_area(self.path, 'p1'), ('Bed', 'lying', 160.0))
        with bdb._read(self.path) as conn:
            old = conn.execute("SELECT * FROM episodes WHERE area = 'Desk'").fetchone()
        self.assertEqual(old['end_ts'], 160.0)

    def test_activity_change_alone_also_opens_a_new_episode(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 100.0)
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'standing', 130.0)
        self.assertEqual(self._episode_count('p1'), 2)
        self.assertEqual(bdb.current_area(self.path, 'p1'), ('Desk', 'standing', 130.0))

    def test_current_area_is_none_for_an_unknown_person(self):
        self.assertIsNone(bdb.current_area(self.path, 'nobody'))

    def test_different_people_are_tracked_independently(self):
        bdb.record(self.path, 'p1', 'Alice', 'Desk', 'sitting', 100.0)
        bdb.record(self.path, 'p2', 'Bob', 'Bed', 'lying', 100.0)
        self.assertEqual(bdb.current_area(self.path, 'p1'), ('Desk', 'sitting', 100.0))
        self.assertEqual(bdb.current_area(self.path, 'p2'), ('Bed', 'lying', 100.0))

    # ---------------------------------------------------------------- close / close_all
    def test_close_ends_the_open_episode(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 100.0)
        bdb.close(self.path, 'p1', 150.0)
        self.assertIsNone(bdb.current_area(self.path, 'p1'))
        with bdb._read(self.path) as conn:
            row = conn.execute("SELECT end_ts FROM episodes WHERE person_key='p1'").fetchone()
        self.assertEqual(row['end_ts'], 150.0)

    def test_close_on_someone_with_no_open_episode_is_harmless(self):
        bdb.close(self.path, 'nobody', 100.0)      # must not raise

    def test_close_all_ends_every_open_episode(self):
        bdb.record(self.path, 'p1', 'Alice', 'Desk', 'sitting', 100.0)
        bdb.record(self.path, 'p2', 'Bob', 'Bed', 'lying', 100.0)
        bdb.close_all(self.path, 200.0)
        self.assertIsNone(bdb.current_area(self.path, 'p1'))
        self.assertIsNone(bdb.current_area(self.path, 'p2'))

    # ---------------------------------------------------------------- rekey
    def test_rekey_moves_the_open_episode_to_the_new_identity(self):
        bdb.record(self.path, 7, 'Someone', 'Desk', 'sitting', 100.0)
        bdb.rekey(self.path, 7, 'Peter', 'Peter')
        self.assertIsNone(bdb.current_area(self.path, 7))
        self.assertEqual(bdb.current_area(self.path, 'Peter'), ('Desk', 'sitting', 100.0))

    def test_rekey_keeps_the_original_start_time(self):
        bdb.record(self.path, 7, 'Someone', 'Desk', 'sitting', 100.0)
        bdb.rekey(self.path, 7, 'Peter', 'Peter')
        stats = bdb.area_stats(self.path, 'Peter', now=160.0)
        self.assertEqual(stats[0]['total_seconds'], 60.0)   # 160 - 100, not reset to 0

    def test_rekey_does_not_touch_past_closed_episodes(self):
        bdb.record(self.path, 7, 'Someone', 'Bed', 'lying', 50.0)
        bdb.record(self.path, 7, 'Someone', 'Desk', 'sitting', 100.0)     # closes the Bed one
        bdb.rekey(self.path, 7, 'Peter', 'Peter')
        with bdb._read(self.path) as conn:
            bed = conn.execute("SELECT person_key FROM episodes WHERE area='Bed'").fetchone()
        self.assertEqual(bed['person_key'], '7')   # sqlite stores the bound int as TEXT-affinity col

    def test_rekey_with_no_open_episode_is_harmless(self):
        bdb.rekey(self.path, 'ghost', 'Peter', 'Peter')     # must not raise

    # ---------------------------------------------------------------- area_stats / activity_stats
    def test_area_stats_sums_and_averages_across_visits(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 0.0)
        bdb.record(self.path, 'p1', 'Someone', 'Bed', 'lying', 60.0)     # Desk visit #1: 60s
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 100.0)  # Bed visit: 40s
        stats = {s['area']: s for s in bdb.area_stats(self.path, 'p1', now=140.0)}
        self.assertEqual(stats['Desk']['visits'], 2)
        self.assertEqual(stats['Desk']['total_seconds'], 60.0 + 40.0)   # 1st Desk visit + still-open one
        self.assertEqual(stats['Desk']['avg_seconds'], 50.0)
        self.assertEqual(stats['Bed']['visits'], 1)
        self.assertEqual(stats['Bed']['total_seconds'], 40.0)

    def test_area_stats_counts_the_open_episode_up_to_now(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting', 100.0)
        stats = bdb.area_stats(self.path, 'p1', now=130.0)
        self.assertEqual(stats[0]['total_seconds'], 30.0)

    def test_area_stats_for_unknown_person_is_empty(self):
        self.assertEqual(bdb.area_stats(self.path, 'nobody', now=100.0), [])

    def test_activity_stats_groups_by_activity(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting (reading)', 0.0)
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'standing', 100.0)
        bdb.record(self.path, 'p1', 'Someone', 'Bed', 'sitting (reading)', 150.0)
        stats = {s['activity']: s for s in bdb.activity_stats(self.path, 'p1', now=200.0)}
        self.assertEqual(stats['sitting (reading)']['visits'], 2)
        self.assertEqual(stats['sitting (reading)']['total_seconds'], 100.0 + 50.0)
        self.assertEqual(stats['standing']['total_seconds'], 50.0)

    def test_activity_stats_can_be_narrowed_to_one_area(self):
        bdb.record(self.path, 'p1', 'Someone', 'Desk', 'sitting (reading)', 0.0)
        bdb.record(self.path, 'p1', 'Someone', 'Bed', 'sitting (reading)', 100.0)
        stats = bdb.activity_stats(self.path, 'p1', area='Bed', now=150.0)
        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0]['total_seconds'], 50.0)

    # ---------------------------------------------------------------- people()
    def test_people_lists_everyone_seen_most_recent_first(self):
        bdb.record(self.path, 'p1', 'Alice', 'Desk', 'sitting', 50.0)
        bdb.record(self.path, 'p2', 'Bob', 'Bed', 'lying', 100.0)
        rows = bdb.people(self.path)
        self.assertEqual([r['person_label'] for r in rows], ['Bob', 'Alice'])

    # ---------------------------------------------------------------- resilience
    def test_record_on_a_bad_path_never_raises(self):
        bad = os.path.join(self.tmp, 'does', 'not', 'exist', 'behavior.db')
        bdb.record(bad, 'p1', 'Someone', 'Desk', 'sitting', 100.0)   # must not raise

    def test_close_all_on_a_bad_path_never_raises(self):
        bad = os.path.join(self.tmp, 'does', 'not', 'exist', 'behavior.db')
        bdb.close_all(bad, 100.0)   # must not raise


if __name__ == '__main__':
    unittest.main()
