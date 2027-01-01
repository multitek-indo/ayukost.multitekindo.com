"""Durable commands, one-shot delivery and optimistic revision checks for a single hub."""
import hashlib
import hmac
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager

from ota_jobs import State, transition
from ota_releases import RELEASE, VERSION

ACTIVE = "state NOT IN ('succeeded','failed','cancelled','rolled_back')"
LIMIT = 3
TTL = {"queued": 45, "precheck": 45, "downloading": 360, "ready": 1800,
       "activating": 180, "verifying": 180, "cancelling": 45}
PUBLIC = ("id", "room", "release_id", "board", "state", "revision", "created_at", "updated_at",
          "actor", "deadline", "progress", "source_version", "previous")


def public(row):
    return {name: row[name] for name in PUBLIC}


def now():
    return int(time.time())


def digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _check(row, revision):
    if not row or type(revision) is not int or row["revision"] != revision:
        raise ValueError("Job berubah. Muat ulang.")


class JobRepository:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def db(self, write=False):
        con = sqlite3.connect(self.path, timeout=3)
        con.row_factory = sqlite3.Row
        try:
            with con:
                if write:
                    con.execute("BEGIN IMMEDIATE")
                yield con
        finally:
            con.close()

    def initialize(self):
        with self.db() as con:
            con.executescript(f"""
            CREATE TABLE IF NOT EXISTS ota_jobs (
                id TEXT PRIMARY KEY, room INTEGER NOT NULL CHECK(room BETWEEN 1 AND 60),
                release_id TEXT NOT NULL, board TEXT NOT NULL, state TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL, actor TEXT NOT NULL, deadline INTEGER NOT NULL,
                source_version TEXT NOT NULL, session TEXT NOT NULL, binding TEXT NOT NULL,
                manifest_hash TEXT NOT NULL, outgoing TEXT NOT NULL DEFAULT '',
                token_hash TEXT NOT NULL DEFAULT '', sequence INTEGER NOT NULL DEFAULT 0,
                command_rev INTEGER NOT NULL DEFAULT 0, progress INTEGER NOT NULL DEFAULT 0,
                permitted INTEGER NOT NULL DEFAULT 0, image_claimed INTEGER NOT NULL DEFAULT 0,
                boot_session TEXT NOT NULL DEFAULT '', previous TEXT NOT NULL DEFAULT ''
            );
            CREATE UNIQUE INDEX IF NOT EXISTS ota_one_per_room ON ota_jobs(room) WHERE {ACTIVE};
            CREATE UNIQUE INDEX IF NOT EXISTS ota_one_per_board ON ota_jobs(board) WHERE {ACTIVE};
            CREATE TABLE IF NOT EXISTS ota_job_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, revision INTEGER NOT NULL,
                state TEXT NOT NULL, actor TEXT NOT NULL, at INTEGER NOT NULL, reason TEXT NOT NULL,
                UNIQUE(job_id, revision)
            );
            CREATE INDEX IF NOT EXISTS ota_rollout ON ota_jobs(release_id, state);
            """)

    @staticmethod
    def _one(con, job):
        row = con.execute("SELECT * FROM ota_jobs WHERE id=?", (job,)).fetchone()
        return dict(row) if row else None

    def get(self, job):
        with self.db() as con:
            return self._one(con, job)

    def jobs(self, active=False):
        with self.db() as con:
            query = "WHERE " + ACTIVE if active else f"ORDER BY ({ACTIVE}) DESC, rowid DESC LIMIT 60"
            return [dict(r) for r in con.execute("SELECT * FROM ota_jobs " + query)]

    def history(self, job):
        with self.db() as con:
            return [dict(r) for r in con.execute(
                "SELECT revision,state,actor,at,reason FROM ota_job_events WHERE job_id=? ORDER BY id", (job,))]

    @staticmethod
    def _policy(con, release):
        states = {r[0] for r in con.execute("SELECT DISTINCT state FROM ota_jobs WHERE release_id=?", (release,))}
        if states & {"failed", "rolled_back", "unknown"}:
            return "halted"
        return "staged" if "succeeded" in states else "canary"

    def policy(self, release):
        with self.db() as con:
            return self._policy(con, release)

    def create(self, room, release_id, board, actor, *, session, source_version, binding, manifest_hash):
        if (type(room) is not int or not 1 <= room <= 60 or not RELEASE.fullmatch(release_id)
                or not re.fullmatch("[0-9a-f]{12}", board) or not re.fullmatch("[0-9a-f]{16}", session)
                or not VERSION.fullmatch(source_version) or not actor.strip() or len(actor) > 32
                or not all(re.fullmatch("[0-9a-f]{64}", v) for v in (binding, manifest_hash))):
            raise ValueError("Identitas OTA tidak valid.")
        job = uuid.uuid4().hex
        with self.db(True) as con:
            policy = self._policy(con, release_id)
            active = con.execute("SELECT release_id FROM ota_jobs WHERE " + ACTIVE).fetchall()
            if policy == "halted":
                raise ValueError("Rilis dihentikan. Periksa riwayat.")
            if len(active) >= LIMIT or (active and (policy == "canary" or any(r[0] != release_id for r in active))):
                raise ValueError("Tunggu canary atau job aktif selesai. Maksimal tiga papan.")
            ts = now()
            con.execute("""INSERT INTO ota_jobs
                (id,room,release_id,board,state,created_at,updated_at,actor,deadline,
                 source_version,session,binding,manifest_hash,outgoing)
                VALUES(?,?,?,?,'queued',?,?,?,?,?,?,?,?,'download')""",
                (job, room, release_id, board, ts, ts, actor, ts + TTL["queued"],
                 source_version, session, binding, manifest_hash))
            con.execute("INSERT INTO ota_job_events VALUES(NULL,?,0,'queued',?,?,'download')", (job, actor, ts))
        return job

    def _record(self, con, row, state, actor, reason, *, issue=False, **changes):
        ts = now()
        revision = row["revision"] + 1
        seq = con.execute("INSERT INTO ota_job_events VALUES(NULL,?,?,?,?,?,?)",
                          (row["id"], revision, state, actor, ts, reason)).lastrowid
        if state not in ("precheck", "downloading", "activating"):
            changes["token_hash"] = ""
        if issue:
            changes.update(sequence=seq, command_rev=revision)
        row.update(state=state, revision=revision, updated_at=ts, deadline=ts + TTL.get(state, 0), outgoing="")
        row.update(changes)
        con.execute("""UPDATE ota_jobs SET state=:state,revision=:revision,updated_at=:updated_at,
            deadline=:deadline,outgoing=:outgoing,token_hash=:token_hash,sequence=:sequence,
            command_rev=:command_rev,progress=:progress,previous=:previous,session=:session,
            boot_session=:boot_session WHERE id=:id""", row)
        return row

    def request(self, job, revision, action, actor, session):
        with self.db(True) as con:
            row = self._one(con, job)
            _check(row, revision)
            if row["deadline"] <= now() or row["session"] != session:
                raise ValueError("Sesi atau waktu job telah berubah.")
            if action == "activate":
                if self._policy(con, row["release_id"]) == "halted":
                    raise ValueError("Rilis dihentikan.")
                state = transition(State(row["state"]), State.ACTIVATING, activation_approved=True)
            elif action == "cancel":
                state = transition(State(row["state"]), State.CANCELLED if row["state"] == "queued"
                                   else State.CANCELLING)
            else:
                raise ValueError("Aksi tidak valid.")
            return self._record(con, row, state.value, actor, action,
                                outgoing="" if state == State.CANCELLED else action)

    def issue(self, job, revision, ticket):
        """Commit the command *before* handing it to the publisher. No automatic redelivery."""
        with self.db(True) as con:
            row = self._one(con, job)
            _check(row, revision)
            op = row["outgoing"]
            if not op or now() >= row["deadline"]:
                raise ValueError("Perintah tidak tersedia.")
            if op != "cancel" and self._policy(con, row["release_id"]) == "halted":
                raise ValueError("Rilis dihentikan.")
            state = "precheck" if op == "download" else row["state"]
            return self._record(con, row, state, "hub", "dispatch " + op, issue=True,
                                token_hash=digest(ticket) if op != "cancel" else "")

    def expire(self, restart=False):
        with self.db(True) as con:
            for entry in con.execute(f"SELECT * FROM ota_jobs WHERE {ACTIVE} AND state!='unknown'").fetchall():
                row = dict(entry)
                if not restart and row["deadline"] > now():
                    continue
                state = "cancelled" if row["state"] == "queued" else "unknown"
                self._record(con, row, state, "hub", "restart" if restart else "timeout",
                             previous=row["state"])

    def activation_permit(self, job, ticket):
        with self.db(True) as con:
            row = self._one(con, job)
            if (not row or row["state"] != "activating" or row["outgoing"] or row["deadline"] <= now()
                    or not 0 <= now() - row["updated_at"] < 12
                    or self._policy(con, row["release_id"]) == "halted"
                    or not hmac.compare_digest(row["token_hash"], digest(ticket))):
                raise ValueError("Izin tidak tersedia.")
            con.execute("UPDATE ota_jobs SET token_hash='',permitted=1 WHERE id=?", (job,))
            return row

    def image_job(self, job, ticket, *, claim=False):
        with self.db(claim) as con:
            row = self._one(con, job)
            if (not row or row["state"] not in ("precheck", "downloading") or row["deadline"] <= now()
                    or row["image_claimed"] or self._policy(con, row["release_id"]) == "halted"
                    or not hmac.compare_digest(row["token_hash"], digest(ticket))):
                raise ValueError("Unduhan tidak tersedia.")
            if claim:
                con.execute("UPDATE ota_jobs SET token_hash='',image_claimed=1 WHERE id=?", (job,))
            return row

    def report(self, job, revision, report, *, board, session, firmware, reconcile_by=None):
        with self.db(True) as con:
            row = self._one(con, job)
            _check(row, revision)
            if ((row["state"] == "unknown") != bool(reconcile_by) or row["outgoing"]
                    or not row["sequence"] or (not reconcile_by and row["deadline"] <= now())
                    or board != row["board"] or report.get("job") != job
                    or report.get("release") != row["release_id"]
                    or any(type(report.get(k)) is not int or report[k] != row[c]
                           for k, c in (("seq", "sequence"), ("rev", "command_rev")))):
                raise ValueError("Laporan tidak sesuai job.")
            before = row["previous"] if reconcile_by else row["state"]
            wanted = report.get("state")
            progress = report.get("progress")
            if not isinstance(wanted, str) or type(progress) is not int or not 0 <= progress <= 100:
                raise ValueError("Laporan tidak valid.")
            after_boot = wanted in ("succeeded", "rolled_back", "verifying")
            if wanted == "ready" and not row["image_claimed"]:
                raise ValueError("Image belum diminta lewat HTTPS.")
            if wanted in ("verifying", "succeeded"):
                if row["boot_session"] and row["boot_session"] != session:
                    raise ValueError("Sesi baru berubah selama verifikasi.")
                row["boot_session"] = session
            if after_boot and not row["permitted"]:
                raise ValueError("Belum ada izin boot lewat HTTPS.")
            expected = row["release_id"][8:] if wanted in ("succeeded", "verifying") else row["source_version"]
            if firmware != expected or (after_boot and session == row["session"]):
                raise ValueError("Versi atau sesi boot tidak cocok.")
            if session != row["session"] and not (after_boot or reconcile_by):
                raise ValueError("Sesi berubah. Rekonsiliasi diperlukan.")
            if wanted == "downloading" and before == "downloading" and not reconcile_by:
                con.execute("UPDATE ota_jobs SET progress=max(progress,?) WHERE id=?", (min(99, progress), job))
                return self._one(con, job)
            if wanted not in ("downloading", "ready", "verifying", "succeeded", "failed", "rolled_back", "cancelled"):
                raise ValueError("Status perangkat tidak valid.")
            if wanted == before and not reconcile_by:
                return row
            # A small image or fast reboot may complete between two correlated polls.
            actor = reconcile_by or "esp32"
            path = {("precheck", "ready"): ["downloading"], ("activating", "succeeded"): ["verifying"]}
            for step in path.get((before, wanted), []) + [wanted]:
                if before != step:
                    transition(State(before), State(step))
                self._record(con, row, step, actor, "reconcile" if reconcile_by else "device",
                             progress=100 if step in ("ready", "succeeded") else progress,
                             session=session if reconcile_by and not after_boot else row["session"])
                before = step
            return row
