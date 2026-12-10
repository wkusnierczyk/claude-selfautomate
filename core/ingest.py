"""Live capture: brings a transcript's new turns into the store, with the reader the replay uses."""
import json
import os
import subprocess
import sys
import time

from core import config as settings
from core.capture import read_turns
from core.cluster import DAY, Miner
from core.replay import transcripts
from core.store import Store, data_dir


def ingest(store, path, config=None, since=0.0):
    """Reads what a transcript gained since the last time. Returns the turns read, the last one complete or not.

    The last turn is always read again the next time: its actions may still be coming, and only the turn after it
    tells whether it was corrected.
    """
    config = config or settings.load()
    path = os.path.abspath(path)
    size = os.path.getsize(path)
    row = store.one("SELECT * FROM transcripts WHERE path=?", path)
    offset, prev = (row["offset"], row["prev_cmd"]) if row and size >= row["size"] else (0, "")
    miner, turns = Miner(store), []
    for turn in read_turns(path, offset, prev):
        turns.append(turn)
        if turn.ts >= since and not settings.is_ignored(turn.repo, config):
            try:
                miner.add(turn)
            except (ValueError, OverflowError) as e:  # UnicodeError among them
                log_failure(e, "capture")  # one turn the store cannot take must not hold up the rest
    if turns:
        offset, prev = turns[-1].offset, turns[-1].prev_command
    with store.write():
        store.run("INSERT INTO transcripts VALUES(?,?,?,?) ON CONFLICT(path) DO UPDATE SET offset=excluded.offset, "
                  "prev_cmd=excluded.prev_cmd, size=excluded.size", path, offset, prev, size)
    return turns


def tidy(store, config, now=None):
    """Drops what has expired, at most once a day."""
    now = time.time() if now is None else now
    if now - store.get_meta("tidied", 0) < DAY:
        return
    store.expire(now, config["keep_days"])
    store.set_meta("tidied", now)
    for row in store.all("SELECT path FROM transcripts"):
        if not os.path.exists(row["path"]):
            store.run("DELETE FROM transcripts WHERE path=?", row["path"])


def is_off(environ=None):
    """Set in the sessions the plugin itself starts (a draft, a verification), so that it does not watch itself."""
    return bool((os.environ if environ is None else environ).get("SELFAUTOMATE_DISABLED"))


def log_failure(error, verb="-"):
    """One line in the data folder: when, the version, the verb, the kind of error and where it was raised.

    The error's message is left out, as it could quote a prompt.
    """
    try:
        folder = data_dir()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        log = folder / "errors.log"
        if log.exists() and log.stat().st_size > 200_000:
            kept = log.read_bytes()[-100_000:]
            log.write_bytes(kept[kept.find(b"\n") + 1:])  # the newer half, from a line's start
        trace = error.__traceback__
        while trace and trace.tb_next:
            trace = trace.tb_next
        where = f"{os.path.basename(trace.tb_frame.f_code.co_filename)}:{trace.tb_lineno}" if trace else "?"
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {settings.version()} {verb} {type(error).__name__} at {where}\n")
    except OSError:
        pass


def add_arguments(sub):
    p = sub.add_parser("capture", help="bring a session's new turns into the store")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--transcript", metavar="FILE")
    what.add_argument("--hook", action="store_true", help="take the transcript from a hook's input, and work in the background")
    p.set_defaults(run=_capture)
    p = sub.add_parser("backfill", help="bring past sessions into the store, so that it does not start empty")
    p.add_argument("--projects", metavar="DIR", help="the transcripts' folder (default: ~/.claude/projects)")
    p.set_defaults(run=_backfill)


def _capture(args):
    if is_off():
        return 0
    # Nothing here may reach the session: not an error, and not a wait.
    try:
        path = args.transcript
        if args.hook:
            path = json.load(sys.stdin).get("transcript_path")
            if path and os.path.isfile(path):
                subprocess.Popen([sys.executable, "-I", os.path.join(os.path.dirname(__file__), "cli.py"), "capture", "--transcript", path],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return 0
        config = settings.load()
        with Store() as store:
            ingest(store, path, config)
            tidy(store, config)
    except Exception as e:  # noqa: BLE001, a capture must never fail a session
        log_failure(e, "capture")
    return 0


def _backfill(args):
    config = settings.load()
    now = time.time()
    unreadable = 0
    with Store() as store:
        before = store.one("SELECT COUNT(*) FROM turns")[0]
        # Oldest first, as they happened.
        for path in sorted(transcripts(args.projects), key=os.path.getmtime):
            try:
                ingest(store, path, config, since=now - config["keep_days"] * DAY)
            except Exception as e:  # noqa: BLE001, one transcript must not cost the others
                log_failure(e, "backfill")
                unreadable += 1
        tidy(store, config)
        after = store.one("SELECT COUNT(*) FROM turns")[0]
        found = store.one("SELECT COUNT(*) FROM clusters WHERE status='candidate'")[0]
    print(f"{after - before} turns added, {after} in the store; {found} repeated requests could become commands."
          + (f" {unreadable} transcripts could not be read." if unreadable else ""))
    return 0
