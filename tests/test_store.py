import json
import os
import sqlite3
import stat
import tempfile
import threading
import unittest

from core.capture import Turn
from core.normalise import normalise
from core.store import DAY, NewerStore, Store


def put(store, n, ts=0.0, prompt="update the changelog", trace=("Edit",), corrected=False, cluster=None):
    turn = Turn(id=f"t{n}", session="s", ts=ts, kind="request", prompt=prompt, repo="/r", corrected=corrected,
                trace=[{"t": t} for t in trace])
    with store.write():
        state = store.put_turn(turn, normalise(prompt), " ".join(trace), normalise(prompt).text.split())
        if cluster:
            store.run("UPDATE turns SET cluster_id=? WHERE id=?", cluster, turn.id)
    return state


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "a", "store.sqlite3")

    def open(self):
        store = Store(self.path)
        self.addCleanup(store.close)
        return store

    def test_only_the_owner_can_read_it(self):
        self.open()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.path)).st_mode), 0o700)

    def test_the_same_turn_twice_is_one_turn(self):
        store = self.open()
        self.assertEqual(put(store, 1), "new")
        self.assertEqual(put(store, 1), "same")
        self.assertEqual(put(store, 1, trace=("Edit", "git commit")), "changed")
        self.assertEqual(store.one("SELECT COUNT(*) FROM turns")[0], 1)
        self.assertEqual(store.document_counts(["changelog"]), ({"changelog": 1}, 1))

    def test_a_correction_is_not_forgotten(self):
        store = self.open()
        put(store, 1, corrected=True)
        put(store, 1, corrected=False)
        self.assertEqual(store.one("SELECT corrected FROM turns")[0], 1)

    def test_similar_turns(self):
        store = self.open()
        with store.write():
            pass
        put(store, 1, prompt="update the changelog", cluster=7)
        put(store, 2, prompt="deploy the site", cluster=8)
        put(store, 3, prompt="update the changelog now")
        self.assertEqual([r["cluster_id"] for r in store.similar_turns(["changelog", 'odd"quote'])], [7])
        self.assertEqual(store.similar_turns([]), [])

    def test_expiry_keeps_the_summaries(self):
        store = self.open()
        with store.write():
            store.run("INSERT INTO clusters VALUES(7,'{}','{}',2,0,1,1,0,0,0,'open',0)")
        put(store, 1, ts=0, cluster=7)
        put(store, 2, ts=100 * DAY, cluster=7)
        self.assertEqual(store.expire(now=100 * DAY), 1)
        self.assertEqual([r["id"] for r in store.all("SELECT id FROM turns")], ["t2"])
        self.assertEqual(store.one("SELECT expired FROM clusters")[0], 1)
        self.assertEqual(store.one("SELECT COUNT(*) FROM turns_fts")[0], 1)
        self.assertEqual(store.document_counts(["changelog"]), ({"changelog": 1}, 1))

    def test_a_failed_write_leaves_nothing(self):
        store = self.open()
        with self.assertRaises(ValueError), store.write():
            store.set_meta("a", 1)
            raise ValueError
        self.assertIsNone(store.get_meta("a"))

    def test_writers_wait_for_each_other(self):
        failures = []

        def work(k):
            try:
                with Store(self.path) as store:
                    for n in range(20):
                        put(store, f"{k}-{n}")
            except Exception as e:  # noqa: BLE001, reported below
                failures.append(e)

        threads = [threading.Thread(target=work, args=(k,)) for k in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(failures, [])
        self.assertEqual(self.open().one("SELECT COUNT(*) FROM turns")[0], 80)

    def test_a_new_store_opened_by_many_at_once(self):
        failures = []
        for n in range(30):
            path, gate = os.path.join(self.dir.name, f"race{n}", "s"), threading.Barrier(6)

            def work():
                gate.wait()
                try:
                    Store(path).close()
                except Exception as e:  # noqa: BLE001, reported below
                    failures.append(e)

            threads = [threading.Thread(target=work) for _ in range(6)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(failures, [])

    def test_an_older_store_is_brought_up(self):
        store = self.open()
        put(store, 1)
        fresh = {r["name"]: r["sql"] for r in store.all("SELECT name, sql FROM sqlite_master WHERE type='table'")}
        indexes = {r["name"] for r in store.all("SELECT name FROM sqlite_master WHERE type='index'")}
        columns = [r["name"] for r in store.all("PRAGMA table_info(predictions)")]
        store.run("DROP TABLE drafts")
        store.run("DROP INDEX predictions_turn")
        store.run("ALTER TABLE clusters DROP COLUMN by_wording")
        for column in ("reason", "shown", "ran"):
            store.run(f"ALTER TABLE predictions DROP COLUMN {column}")
        store.run("PRAGMA user_version=1")
        store.close()
        with Store(self.path) as again:
            self.assertEqual(again.one("SELECT COUNT(*) FROM turns")[0], 1)
            self.assertEqual({r["name"] for r in again.all("SELECT name FROM sqlite_master WHERE type='table'")}, set(fresh))
            self.assertEqual({r["name"] for r in again.all("SELECT name FROM sqlite_master WHERE type='index'")}, indexes)
            self.assertEqual([r["name"] for r in again.all("PRAGMA table_info(predictions)")], columns)

    def test_verdicts_of_the_old_way_do_not_stand(self):
        for version in (4, 6):
            with self.subTest(version):
                for suffix in ("", "-wal", "-shm"):
                    if os.path.exists(self.path + suffix):
                        os.remove(self.path + suffix)
                self.verdicts_fall(version)

    def verdicts_fall(self, version):
        store = self.open()
        turn = Turn(id="t", session="s", ts=0.0, kind="request", prompt="x", trace=[{"t": "gh api", "r": "R0"}, {"t": "Edit", "r": "R1", "e": 1}])
        with store.write():
            store.put_turn(turn, normalise("x"), "[]", ["x"])
            store.run("INSERT INTO commands(name, scope, path, risk, level, opted_in, status, sidecar_json) VALUES('x','user','/x','R0',4,1,'active','{\"a\": 1}')")
            store.run("INSERT INTO transcripts VALUES('/t', 5, '', 9)")
        if version < 5:
            store.run("ALTER TABLE clusters DROP COLUMN by_wording")
        store.run(f"PRAGMA user_version={version}")
        store.close()
        with Store(self.path) as again:
            self.assertEqual(json.loads(again.one("SELECT trace_json FROM turns")[0]), [{"t": "gh api", "r": "R2"}, {"t": "Edit", "r": "R2", "e": 1}])
            command = again.one("SELECT * FROM commands")
            record = json.loads(command["sidecar_json"])
            self.assertEqual((command["risk"], command["opted_in"], record["unproven"], record["a"]), ("R2", 0, True, 1))
            self.assertGreater(record["edited"], 1.7e9)
            self.assertEqual(again.one("SELECT COUNT(*) FROM transcripts")[0], 0)

    def test_a_newer_store_is_refused(self):
        self.open()
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA user_version=999")
        db.close()
        with self.assertRaises(NewerStore):
            Store(self.path)


if __name__ == "__main__":
    unittest.main()
