"""The event store: one SQLite file with the turns, the clusters, the commands and the predictions.

Everything in it has been through `normalise`: no tool output, no file contents, no replies, no recognised secret.
"""
import json
import os
import sqlite3
import time
from pathlib import Path

VERSION = 7
KEEP_TURNS_DAYS = 90
DAY = 86400

_SCHEMA = """
CREATE TABLE turns(
  id TEXT PRIMARY KEY, session TEXT NOT NULL, repo TEXT NOT NULL, branch TEXT NOT NULL, ts REAL NOT NULL,
  kind TEXT NOT NULL, cmd TEXT NOT NULL, prompt TEXT NOT NULL, prompt_norm TEXT NOT NULL, slots_json TEXT NOT NULL,
  trace_json TEXT NOT NULL, trace_sig TEXT NOT NULL, files_json TEXT NOT NULL, prev_cmd TEXT NOT NULL,
  corrected INTEGER NOT NULL, cluster_id INTEGER);
CREATE INDEX turns_ts ON turns(ts);
CREATE INDEX turns_session ON turns(session, ts);
CREATE INDEX turns_cluster ON turns(cluster_id, ts);
CREATE TABLE clusters(
  id INTEGER PRIMARY KEY, centroid_json TEXT NOT NULL, trace_json TEXT NOT NULL, support INTEGER NOT NULL,
  expired INTEGER NOT NULL DEFAULT 0, sessions INTEGER NOT NULL, days INTEGER NOT NULL, first_seen REAL NOT NULL,
  last_seen REAL NOT NULL, value REAL NOT NULL, status TEXT NOT NULL, by_wording INTEGER NOT NULL DEFAULT 0);
CREATE TABLE commands(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, scope TEXT NOT NULL, repo TEXT NOT NULL DEFAULT '', cluster_id INTEGER,
  path TEXT NOT NULL, risk TEXT NOT NULL, level INTEGER NOT NULL, opted_in INTEGER NOT NULL DEFAULT 0,
  version INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL, sidecar_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(name, scope, repo));
CREATE TABLE predictions(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, session TEXT NOT NULL, repo TEXT NOT NULL, turn_id TEXT NOT NULL,
  cmd_id INTEGER, p REAL NOT NULL, layer INTEGER NOT NULL, shown_as TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '', shown REAL NOT NULL DEFAULT 0, ran REAL NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX predictions_turn ON predictions(turn_id);
CREATE INDEX predictions_cmd ON predictions(cmd_id, repo, ts);
CREATE TABLE drafts(
  cluster_id INTEGER PRIMARY KEY, name TEXT NOT NULL, text TEXT NOT NULL, record_json TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE terms(term TEXT PRIMARY KEY, n INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE transcripts(path TEXT PRIMARY KEY, offset INTEGER NOT NULL, prev_cmd TEXT NOT NULL, size INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE VIRTUAL TABLE turns_fts USING fts5(stems, tokenize="unicode61 tokenchars '_'");
"""

# What takes a store from version N to N+1. Never edit one that a release has shipped.
_MIGRATIONS = {
    1: ["CREATE TABLE drafts(cluster_id INTEGER PRIMARY KEY, name TEXT NOT NULL, text TEXT NOT NULL, record_json TEXT NOT NULL, created REAL NOT NULL)"],
    2: ["ALTER TABLE predictions ADD COLUMN reason TEXT NOT NULL DEFAULT ''", "CREATE UNIQUE INDEX predictions_turn ON predictions(turn_id)"],
    3: ["ALTER TABLE predictions ADD COLUMN shown REAL NOT NULL DEFAULT 0", "ALTER TABLE predictions ADD COLUMN ran REAL NOT NULL DEFAULT 0"],
    # Classes are judged anew by an allow-list. What was kept is a verdict of the old way, so none of it stands: every
    # action counts as R2 until its transcript is read again, and every command until its own next runs.
    4: ["""UPDATE turns SET trace_json=REPLACE(REPLACE(trace_json, '"r": "R0"', '"r": "R2"'), '"r": "R1"', '"r": "R2"')""",
        "DELETE FROM transcripts", "DELETE FROM drafts",
        """UPDATE commands SET risk='R2', opted_in=0, sidecar_json=json_set(sidecar_json, '$.unproven', json('true'),
           '$.risk_by', 'a verdict of an older version', '$.edited', CAST(strftime('%s','now') AS REAL))"""],
    5: ["ALTER TABLE clusters ADD COLUMN by_wording INTEGER NOT NULL DEFAULT 0"],
}
# 0.7.1 reads quoted shell words and skill names more strictly, so again no earlier verdict stands.
_MIGRATIONS[6] = _MIGRATIONS[4]


def data_dir():
    """Where the store lives. One place however the plugin is loaded, so that its history does not split."""
    if os.environ.get("SELFAUTOMATE_HOME"):
        return Path(os.environ["SELFAUTOMATE_HOME"]).expanduser()
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "selfautomate"


class NewerStore(RuntimeError):
    """The store was written by a newer version of the plugin."""


class Store:
    def __init__(self, path=None):
        self.path = str(path or data_dir() / "store.sqlite3")
        if self.path != ":memory:":
            folder = Path(self.path).parent
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not os.path.exists(self.path):
                os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        # Autocommit: transactions are explicit, through `with store.write():`.
        self.db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            if self.path != ":memory:":
                self._use_wal()
            self.db.execute("PRAGMA synchronous=NORMAL")
            self._migrate()
        except BaseException:
            self.db.close()
            raise

    def _use_wal(self, patience=10.0):
        """Switches to write-ahead logging. SQLite does not wait for a lock here, whatever the timeout, so this does."""
        until = time.monotonic() + patience
        while True:
            try:
                if self.db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                    self.db.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError:
                if time.monotonic() > until:
                    raise
                time.sleep(0.01)

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def write(self):
        return _Transaction(self.db)

    def _migrate(self):
        if self._version() == VERSION:
            return
        with self.write():
            have = self._version()  # again, now that no other process can be creating it
            if have > VERSION:
                raise NewerStore(f"{self.path} is from a newer version of selfautomate (schema {have}, this one knows {VERSION})")
            if have == 0:
                for statement in _SCHEMA.split(";\n"):
                    if statement.strip():
                        self.db.execute(statement)
                have = VERSION
            while have < VERSION:
                for statement in _MIGRATIONS[have]:
                    self.db.execute(statement)
                have += 1
            self.db.execute(f"PRAGMA user_version={VERSION}")

    def _version(self):
        return self.db.execute("PRAGMA user_version").fetchone()[0]

    def all(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def run(self, sql, *args):
        return self.db.execute(sql, args)

    def get_meta(self, key, default=None):
        row = self.one("SELECT value FROM meta WHERE key=?", key)
        return json.loads(row["value"]) if row else default

    def set_meta(self, key, value):
        self.run("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, json.dumps(value))

    def put_turn(self, turn, normal, trace_sig, stems):
        """Writes a turn, new or read again. Returns 'new', 'changed' (its actions did) or 'same'."""
        old = self.one("SELECT rowid, trace_sig, corrected FROM turns WHERE id=?", turn.id)
        if old:
            self.run("UPDATE turns SET trace_json=?, trace_sig=?, files_json=?, corrected=? WHERE id=?",
                     json.dumps(turn.trace), trace_sig, json.dumps(turn.files), int(turn.corrected or old["corrected"]), turn.id)
            return "changed" if old["trace_sig"] != trace_sig else "same"
        row = self.run(
            "INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
            turn.id, turn.session, turn.repo, turn.branch, turn.ts, turn.kind, turn.command, normal.masked, normal.text,
            json.dumps(normal.slots), json.dumps(turn.trace), trace_sig, json.dumps(turn.files), turn.prev_command, int(turn.corrected))
        self.run("INSERT INTO turns_fts(rowid, stems) VALUES(?,?)", row.lastrowid, " ".join(stems))
        for term in set(stems):
            self.run("INSERT INTO terms VALUES(?,1) ON CONFLICT(term) DO UPDATE SET n=n+1", term)
        return "new"

    def similar_turns(self, stems, limit=40):
        """Clustered turns that share words with these, the best match first."""
        query = " OR ".join('"%s"' % s.replace('"', "") for s in dict.fromkeys(stems))
        if not query:
            return []
        return self.all(
            "SELECT t.id, t.cluster_id FROM turns_fts f JOIN turns t ON t.rowid=f.rowid "
            "WHERE turns_fts MATCH ? AND t.cluster_id IS NOT NULL ORDER BY bm25(turns_fts) LIMIT ?", query, limit)

    def document_counts(self, terms):
        """(how many of these turns hold each term, the number of turns)."""
        terms, counts = list(terms), {}
        for i in range(0, len(terms), 500):
            part = terms[i:i + 500]
            marks = ",".join("?" * len(part))
            counts.update((r["term"], r["n"]) for r in self.all(f"SELECT term, n FROM terms WHERE term IN ({marks})", *part))
        return counts, self.one("SELECT COUNT(*) FROM turns")[0]

    def expire(self, now=None, keep_days=KEEP_TURNS_DAYS):
        """Drops raw turns older than `keep_days`. Cluster summaries and prediction statistics stay."""
        before = (time.time() if now is None else now) - keep_days * DAY
        with self.write():
            for row in self.all("SELECT cluster_id, COUNT(*) AS n FROM turns WHERE ts<? AND cluster_id IS NOT NULL GROUP BY cluster_id", before):
                self.run("UPDATE clusters SET expired=expired+? WHERE id=?", row["n"], row["cluster_id"])
            for row in self.all("SELECT f.rowid, f.stems FROM turns_fts f JOIN turns t ON t.rowid=f.rowid WHERE t.ts<?", before):
                for term in set(row["stems"].split()):
                    self.run("UPDATE terms SET n=n-1 WHERE term=?", term)
                self.run("DELETE FROM turns_fts WHERE rowid=?", row["rowid"])
            self.run("DELETE FROM terms WHERE n<=0")
            return self.run("DELETE FROM turns WHERE ts<?", before).rowcount


class _Transaction:
    """BEGIN IMMEDIATE, so that two writers wait for each other rather than fail half way. Nests as one."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.outer = self.db.in_transaction
        if not self.outer:
            self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, kind, *_):
        if not self.outer:
            self.db.execute("ROLLBACK" if kind else "COMMIT")
