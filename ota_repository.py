"""Development-only OTA job storage. Not connected to production or MQTT."""
import sqlite3
import time
import uuid
from contextlib import closing
from ota_jobs import State, transition

class JobRepository:
    def __init__(self, path):
        self.path = path

    def connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def initialize(self):
        with closing(self.connect()) as con, con:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS ota_jobs (
                id TEXT PRIMARY KEY,
                room INTEGER NOT NULL CHECK(room BETWEEN 1 AND 60),
                release_id TEXT NOT NULL,
                board TEXT NOT NULL,
                state TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                actor TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS ota_one_unresolved_per_room
            ON ota_jobs(room) WHERE state NOT IN
                ('succeeded','failed','cancelled','rolled_back');
            CREATE TABLE IF NOT EXISTS ota_job_events (
                id INTEGER PRIMARY KEY,
                job_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                state TEXT NOT NULL,
                actor TEXT NOT NULL,
                at INTEGER NOT NULL,
                UNIQUE(job_id, revision)
            );
            """)

    def create(self, room, release_id, board, actor):
        if type(room) is not int or not 1 <= room <= 60:
            raise ValueError("invalid room")
        for value in (release_id, board, actor):
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise ValueError("invalid identity")
        job_id = uuid.uuid4().hex
        now = int(time.time())
        with closing(self.connect()) as con, con:
            con.execute("INSERT INTO ota_jobs VALUES (?,?,?,?,?,0,?,?,?)",
                        (job_id, room, release_id, board, State.QUEUED.value, now, now, actor))
            con.execute("INSERT INTO ota_job_events(job_id,revision,state,actor,at) VALUES (?,0,?,?,?)",
                        (job_id, State.QUEUED.value, actor, now))
        return job_id

    def advance(self, job_id, revision, requested, actor, *, activation_approved=False):
        if type(revision) is not int or revision < 0:
            raise ValueError("invalid revision")
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
            raise ValueError("invalid actor")
        with closing(self.connect()) as con, con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT * FROM ota_jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["revision"] != revision:
                raise ValueError("missing job or stale revision")
            state = transition(State(row["state"]), requested,
                               activation_approved=activation_approved)
            now = int(time.time())
            con.execute("UPDATE ota_jobs SET state=?,revision=?,updated_at=? WHERE id=?",
                        (state.value, revision+1, now, job_id))
            con.execute("INSERT INTO ota_job_events(job_id,revision,state,actor,at) VALUES (?,?,?,?,?)",
                        (job_id, revision+1, state.value, actor, now))
        return revision+1

    def get(self, job_id):
        with closing(self.connect()) as con:
            row = con.execute("SELECT * FROM ota_jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

# Caller must authenticate actors, verify release and device binding, and
# reconcile unknown jobs. No automatic dispatch, expiry or release storage yet.
