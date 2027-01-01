"""Only run in a disposable hosted CI runner, never on a VPS."""
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

import pexpect

if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
    sys.exit("CI hosted runner required")


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def perform(script, initial=False, needs_reset=True):
    p = pexpect.spawn("sudo", ["env","PATH="+os.environ["PATH"],"bash",str(script), *([] if initial else ["--preproduction"])],
                      timeout=160, encoding="utf-8", echo=False)
    p.logfile_read = sys.stdout
    if initial:
        pw = secrets.token_urlsafe(24)
        for question in ("Kata sandi awal admin", "Ulangi kata sandi"):
            p.expect_exact(question)
            p.sendline(pw)
    if not initial and needs_reset:
        pw = secrets.token_urlsafe(24)
        for question in ("Password sementara untuk reset pengguna", "Ulangi password sementara"):
            p.expect_exact(question)
            p.sendline(pw)
    p.expect(pexpect.EOF)
    p.close()
    assert p.exitstatus == 0


def sql(statement):
    return run("sudo","-u","ayukost","python3","-c",
               "import sqlite3,sys; db=sqlite3.connect('/var/lib/ayukost/ayukost.sqlite3'); "
               "print(db.execute(sys.argv[1]).fetchall()); db.commit()",statement)


def health():
    return run("curl", "-fsS", "-H","Host: ayukost.example", "http://127.0.0.1:18960/api/health")


baseline = "e1503660453d1a600e7d020fad07d561d98d3c5f"
with tempfile.TemporaryDirectory() as folder:
    if subprocess.run(["git","cat-file","-e",baseline+"^{commit}"]).returncode:
        sys.exit("Baseline is missing. Use the recorded pre-MQTT revision.")
    blob = subprocess.check_output(["git", "archive", baseline])
    subprocess.run(["tar","-x","-C",folder],input=blob,check=True)
    perform(Path(folder)/"deploy/install.sh",initial=True)
    sql("UPDATE rooms SET tenant='QA',start='2026-03-31',paid=4,grace=3 WHERE id=41")
    sql("INSERT INTO users(name,password) SELECT 'operator',password FROM users WHERE admin=1")
    sql("UPDATE broker SET host='broker.example',username='tester'")
    key = run("sudo","sha256sum","/var/lib/ayukost/broker.key")
    drop="/etc/systemd/system/ayukost.service.d"
    run("sudo","mkdir","-p",drop)
    subprocess.run(["sudo","tee",drop+"/cloudflare.conf"],
                   input=b"[Service]\nEnvironment=AYUKOST_HOSTS=127.0.0.1,ayukost.example\nEnvironment=AYUKOST_HTTPS=1\n",
                   stdout=subprocess.DEVNULL,check=True)
    perform("deploy/upgrade.sh")
    assert "mqtt-1" in health() and '"version":"1.3.0-lab"' in health()
    assert Path("/opt/ayukost/manual_control.py").is_file()
    assert Path("/opt/ayukost/ota_api.py").is_file()
    assert not Path("/var/lib/ayukost/ota-lab").exists()
    assert '"monitor_only":true' in health()
    print("PASS preproduction monitor-only guard")
    pid = run("systemctl", "show", "ayukost.service", "--property=MainPID", "--value")
    run("sudo", "bash", "deploy/upgrade.sh", "--check")
    sql("UPDATE devices SET automatic=1 WHERE room=15")
    for option in ("--check", "--rollback-ota-lab"):
        result = subprocess.run(["sudo", "bash", "deploy/upgrade.sh", option], capture_output=True, text=True)
        assert result.returncode != 0 and "Ada kamar otomatis" in result.stderr
    assert pid == run("systemctl", "show", "ayukost.service", "--property=MainPID", "--value")
    sql("UPDATE devices SET automatic=0 WHERE room=15")
    print("PASS check-only, saved AUTO guard and rejected rollback without service restart")
    assert "simulation" in health()
    assert key == run("sudo","sha256sum","/var/lib/ayukost/broker.key")
    assert sql("SELECT count(*) FROM devices") == "[(60,)]"
    assert sql("SELECT count(*) FROM devices WHERE first_reply_at=0") == "[(60,)]"
    assert sql("SELECT count(*) FROM users") == "[(2,)]"
    assert sql("SELECT host,active FROM broker") == "[('broker.example', 0)]"
    assert sql("SELECT tenant,paid,grace FROM rooms WHERE id=41") == "[('QA', 4, 3)]"
    print("PASS legacy upgrade, lease, users, broker key, inactive profile and public Host")
    # Prepare a real backup with the installed interpreter and check that
    # the staged copy preserves account/room data without touching runtime.
    backup = run("sudo", "bash", "deploy/backup.sh").split()[-1]
    dest = str(Path(folder)/"verified")
    run("sudo", "/opt/ayukost/.venv/bin/python", "-I", "deploy/prepare_restore.py", backup, dest)
    run("sudo", "chown", "-R", str(os.getuid()), dest)  # disposable runner fixture
    check = run("sudo", "python3", "-c",
                "import sqlite3,sys; db=sqlite3.connect(sys.argv[1]); "
                "print(db.execute('SELECT tenant,paid FROM rooms WHERE id=41').fetchone())",
                dest+"/ayukost.sqlite3")
    assert check == "('QA', 4)"
    print("PASS offline preparation of real backup from upgraded service")
    run("sudo","bash","deploy/upgrade.sh","--rollback-ota-lab")
    assert not Path(drop, "90-ayukost-monitor-only.conf").exists()
    assert "mqtt-1" not in health() and "simulation" in health()
    assert sql("SELECT count(*) FROM users") == "[(2,)]"
    print("PASS rollback + retained data")

    # Exercise the exact pre-production predecessor when present in Git history.
    r03 = "f4f259f11dc891538f5cca0d4b169b52e9eed12a"
    if subprocess.run(["git","cat-file","-e",r03+"^{commit}"]).returncode == 0:
        path = Path(folder)/"r03"
        path.mkdir()
        subprocess.run(["tar","-x","-C",str(path)],
                       input=subprocess.check_output(["git","archive",r03]),check=True)
        # Only the disposable CI database. Undo the additive column left by
        # the previous rollback to reproduce an unmodified 1.2.3 schema.
        sql("ALTER TABLE devices DROP COLUMN first_reply_at")
        # The historical script predates bounded recovery. Isolate the second
        # scenario, then deliberately exercise rate limiting in the new one.
        run("sudo", "systemctl", "reset-failed", "ayukost.service")
        subprocess.run(["sudo","tee",drop+"/ci-start-limit.conf"],
                       input=b"[Unit]\nStartLimitIntervalSec=300\nStartLimitBurst=1\n",
                       stdout=subprocess.DEVNULL,check=True)
        perform(path/"deploy/upgrade.sh", needs_reset=False)
        assert '"version":"1.2.3"' in health() and '"monitor_only":true' in health()
        result = subprocess.run(["sudo","bash","deploy/upgrade.sh","--rollback-r04"],capture_output=True)
        assert result.returncode != 0 and b"Checkpoint tidak cocok" in result.stderr
        assert '"version":"1.2.3"' in health()
        perform("deploy/upgrade.sh", needs_reset=False)
        assert '"version":"1.3.0-lab"' in health() and '"monitor_only":true' in health()
        assert sql("SELECT count(*) FROM devices WHERE first_reply_at=0") == "[(60,)]"
        sql("UPDATE devices SET first_reply_at=1700000000 WHERE room=15")
        rollback = run("sudo","bash","deploy/upgrade.sh","--rollback-ota-lab")
        assert rollback.count("Satu percobaan ulang") == 1, rollback
        assert run("systemctl","show","ayukost.service","--property=StartLimitBurst","--value") == "1"
        print("PASS rate-limited rollback recovered once and kept the test unit limit")
        assert '"version":"1.2.3"' in health() and '"monitor_only":true' in health()
        assert sql("SELECT first_reply_at FROM devices WHERE room=15") == "[(1700000000,)]"
        assert sql("SELECT tenant,paid,grace FROM rooms WHERE id=41") == "[('QA', 4, 3)]"
        assert key == run("sudo","sha256sum","/var/lib/ayukost/broker.key")
        print("PASS 1.2.3 -> 1.3.0-lab -> 1.2.3, Pantau guard, key, first contact and room preserved")
    else:
        print("SKIP 1.2.3 history unavailable")
    run("sudo","systemctl","disable","--now","ayukost.service")
