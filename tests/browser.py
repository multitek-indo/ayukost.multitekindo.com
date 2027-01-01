"""Browser regression with isolated, synthetic tenants. Run from the repository root."""
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import storage


def ota_checks(page):
    """Browser actions with synthetic board states. No real broker or firmware."""
    nav = page.locator('[data-action=nav][data-id=ota]')
    nav.click()
    expect(page.locator("#content")).to_contain_text("OTA dinonaktifkan")
    job = dict(room=1, board="aabbccddeeff", id="1"*32, release_id="ayukost-1.0.5", revision=2,
               updated_at=int(time.time()), state="downloading", progress=42)
    devices = [dict(room=1, board=job["board"], version="1.0.4", slot=1966080, activation=True, manual=False,
                    revision="c"*64, reason="")]
    view = dict(enabled=True, activation=True, devices=devices, jobs=[], releases=[
        dict(release_id=job["release_id"], version="1.0.5", minimum_version="1.0.4",
             contact_pin=-1, size=1024, sha256="d"*64, rollout="canary")])
    writes = []

    def api(route):
        request = route.request
        if request.method == "POST":
            writes.append(request.post_data_json)
            if request.url.endswith("/jobs"):
                view["jobs"] = [job]
            elif request.url.endswith("/activate"):
                job.update(state="activating")
            route.fulfill(json=job)
        elif "/jobs/" in request.url:
            route.fulfill(json=dict(**job, events=[dict(at=job["updated_at"], state=job["state"],
                actor="admin", reason="activate", revision=3)]))
        else:
            route.fulfill(json=view)

    page.route("**/api/ota**", api)
    page.click("[data-action=otaRefresh]")
    page.click("[data-action=otaStart]")
    page.select_option("#otaDownload [name=release]", job["release_id"])
    page.select_option("#otaDownload [name=room]", "1")
    page.click("#otaDownload button.primary")
    expect(page.locator("#otaJobs")).to_contain_text("42%")
    for width in (360, 1440):
        page.set_viewport_size(dict(width=width, height=900))
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    job.update(state="ready", revision=3)
    devices[0]["manual"] = True
    page.click("[data-action=otaRefresh]")
    expect(page.locator("[data-action=otaActivate]")).to_be_disabled()
    devices[0]["manual"] = False
    page.click("[data-action=otaRefresh]")
    page.click("[data-action=otaActivate]")
    page.fill("#confirmOtaRoom", "2")
    page.click("[data-action=otaConfirm]")
    expect(page.locator("#dialog .error")).to_contain_text("belum cocok")
    assert len(writes) == 1
    page.fill("#confirmOtaRoom", "1")
    page.click("[data-action=otaConfirm]")
    expect(page.locator("#otaJobs")).to_contain_text("Menunggu boot")
    assert writes == [dict(room=1, revision="c"*64, release_id=job["release_id"]),
                      dict(confirm_room=1, revision=3)]
    page.click("[data-action=otaHistory]")
    expect(page.locator("#dialog")).to_contain_text("admin")
    page.click("#dialog [data-action=close]")
    page.unroute("**/api/ota**", api)
    page.click("[data-action=nav][data-id=mqtt]")
    print("PASS OTA disabled, download, progress, manual gate, explicit confirmation and history")


def presence_checks(page, url):
    """Render 660 initial timeouts, then a mix of live, lost and faulty devices."""
    snapshot = page.request.get(url + "/api/mqtt").json()
    rows = snapshot["devices"]
    snapshot.update(active=True, host="lab.example", port=443, tls=True, monitor_only=True)
    for d in rows:
        d.update(configured=True, connected=True, presence="unseen", host="lab.example",
                 missed_pings=11, timeouts=11, initial_timeouts=11)
    snapshot["operations"].update(timeouts=660, initial_timeouts=660, operational_timeouts=0)
    writes = []
    def mqtt(route):
        if route.request.method != "GET":
            writes.append(route.request.method)
        route.fulfill(json=snapshot)

    pattern = "**/api/mqtt**"
    page.route(pattern, mqtt)
    page.evaluate("pollDevices()")
    live = page.locator("#deviceLive")
    expect(live.locator(".cell.empty")).to_have_count(60)
    expect(live.locator(".cell.off")).to_have_count(0)
    expect(live).to_contain_text("Belum terdeteksi 60")
    expect(page.locator("#brokerSummary")).to_contain_text("topik balasan diterima untuk 60 dari 60")
    expect(page.locator("#operationSummary")).to_contain_text("Timeout operasional 0")
    expect(page.locator("#operationSummary")).to_contain_text("Ping awal tanpa balasan 660")
    page.screenshot(path="previews/mqtt-menunggu.png", full_page=True, animations="disabled")
    rows[0].update(presence="online", online=True, seen=int(time.time()), kind="bench",
                   first_reply_at=int(time.time()), reported=False, missed_pings=0)
    rows[1].update(presence="retrying", missed_pings=1, timeouts=12)
    rows[2].update(presence="fault", missed_pings=2, timeouts=13, warning="2 ping berturut-turut tanpa balasan.")
    snapshot["operations"].update(timeouts=663, operational_timeouts=3)
    page.evaluate("pollDevices()")
    expect(live.locator(".cell.active")).to_have_count(1)
    expect(live.locator(".cell.grace")).to_have_count(1)
    expect(live.locator(".cell.off")).to_have_count(1)
    expect(live.locator(".cell.empty")).to_have_count(57)
    expect(page.locator("#operationSummary")).to_contain_text("Timeout operasional 3")
    for width in (1440,360):
        page.set_viewport_size({"width":width, "height":860})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=f"previews/mqtt-status-{width}.png", full_page=True, animations="disabled")
    for name, number in (("retrying", "2"), ("fault", "3"), ("unseen", "4")):
        button = live.locator(f'.legend [data-id="{name}"]')
        button.click()
        page.evaluate("pollDevices()")
        expect(button).to_have_attribute("aria-pressed","true")
        expect(live.locator(".cell").first).to_have_attribute("data-id", number)
        button.click()
    live.locator('.cell[data-id="4"]').click()
    expect(page.locator("#deviceStatus")).to_contain_text("Belum ada balasan yang cocok")
    expect(page.locator("[data-action=modeConfirm]")).to_be_disabled()
    expect(page.locator("[data-action=benchOn]")).to_be_disabled()
    assert page.evaluate("dialog.scrollWidth<=dialog.clientWidth")
    page.locator('#dialog [data-action=close]').click()
    assert not writes
    page.unroute(pattern, mqtt)
    page.set_viewport_size({"width":1440,"height":980})
    page.evaluate("pollDevices()")
    expect(live).to_contain_text("Belum diatur 60")
    print("PASS presence, 660 initial misses, filters, mobile and no writes")


def manual_checks(page, url):
    """Drive the UI against an explicit bench fixture. No external broker."""
    snapshot = page.request.get(url + "/api/mqtt").json()
    device = snapshot["devices"][58]  # empty room 59, no sample tenant
    cell = page.locator('#deviceLive [data-id="59"][data-action="device"]')
    start = page.locator('[data-action=startCheck]')
    status = page.locator('#checkStatus')
    close = page.locator('#dialog [data-action=close]')

    def open_panel():
        cell.click()
        page.locator('[data-action=manualCheck]').click()
        expect(page.locator('#manualCheck')).to_contain_text("ayukost-esp-59")

    cell.click()
    expect(page.locator('[data-action=benchOn]')).to_be_disabled()
    expect(page.locator('[data-action=benchOff]')).to_be_disabled()
    page.locator('[data-action=manualCheck]').click()
    expect(start).to_be_disabled()
    close.click()

    device.update(configured=True, connected=True, online=True, presence="online", reported=False, kind="bench",
                  host="lab.example", seen=int(time.time())-2, probe_ok=True, bench_revision="59:0:2:0")
    writes = []
    stale_reads = []
    scenario = "success"

    def mqtt(route):
        request = route.request
        if request.method == "GET":
            if scenario == "stale" and device["completed_probe"] == "old":
                stale_reads.append(True)
            route.fulfill(json=snapshot)
            return
        writes.append((request.method, request.url, request.post_data_json))
        if request.url.endswith("/manual"):
            if request.method == "POST":
                body = request.post_data_json
                device.update(manual_override=True, manual_target=body["target"], manual_sent=False,
                              manual_revision="lease-revision", manual_remaining=300, manual_ack_at=0)
                route.fulfill(json={"accepted":True, "room":59, "device":device["device"],
                                    "target":body["target"], "expires":int(time.time())+300,
                                    "revision":"lease-revision"})
            else:
                device.update(manual_override=False, manual_target=None, manual_sent=False,
                              manual_revision="", manual_remaining=0, manual_ack_at=0)
                route.fulfill(json={"cancelled":True, "room":59, "revision":"lease-revision"})
            return
        if request.url.endswith("/bench"):
            device["reported"] = request.post_data_json["on"]
            route.fulfill(json={"room":59, "device":device["device"], "id":"a"*24,
                                "at":int(time.time()), "on":device["reported"], "elapsed_ms":45})
            return
        if request.url.endswith("/diagnose"):
            connected = scenario != "broker"
            route.fulfill(json={"room":59, "device":device["device"], "at":int(time.time()),
                                "connected":connected, "subscribed":connected, "published":connected,
                                "bridge":scenario not in ("bridge","broker"), "peers":59, "peers_online":58,
                                "reply":scenario in ("success","bridge"), "kind":"bench", "on":False,
                                "elapsed_ms":80, "id":"b"*24 if connected else ""})
            return
        token = f"probe-{len(writes)}"
        device.update(completed_probe=token, probe_ok=True, seen=int(time.time()))
        if scenario == "stale":
            device.update(completed_probe="old")
        if scenario == "disconnect":
            device.update(connected=False, online=False, presence="retrying")
        route.fulfill(json={"queued":True, "probe":token})

    pattern = "**/api/mqtt**"
    page.route(pattern, mqtt)
    page.evaluate("pollDevices()")
    expect(cell).to_have_attribute("title", "Kamar 59 · ESP32 uji online · Utama")
    page.set_viewport_size({"width":360,"height":800})
    cell.click()
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.locator("[data-action=benchOn]").click()
    assert not writes
    for on in (True, False):
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("[data-action=benchOn]" if on else "[data-action=benchOff]").click()
        expect(page.locator("#benchResult")).to_contain_text("ACK BENCH ON" if on else "ACK BENCH OFF")
        expect(page.locator("#deviceStatus")).to_contain_text("Menunggu pembaruan")
    assert writes == [("POST", url + "/api/mqtt/59/bench", {"on":on,"revision":"59:0:2:0"})
                      for on in (True, False)]
    writes.clear()
    expect(page.locator("#benchResult")).to_contain_text("45 ms")
    assert page.evaluate("dialog.scrollWidth<=dialog.clientWidth")
    page.screenshot(path="previews/bench-command.png", animations="disabled")
    trace = page.locator("#traceReport")
    page.locator("[data-action=trace]").click()
    expect(trace.locator(".active")).to_have_count(6)
    expect(trace).to_contain_text("80 ms")
    expect(trace).to_contain_text("ESP32 uji · OFF")
    expect(trace).to_contain_text("GPIO dan relay fisik tidak diuji")
    assert page.evaluate("dialog.scrollWidth<=dialog.clientWidth")
    page.screenshot(path="previews/jalur-mqtt.png", animations="disabled")
    scenario = "no-board"
    page.locator("[data-action=trace]").click()
    expect(trace).to_contain_text("Belum pasti")
    expect(trace).to_contain_text("PUBACK")
    expect(trace).not_to_contain_text("ESP32 uji · OFF")
    scenario = "broker"
    page.locator("[data-action=trace]").click()
    expect(trace.locator(".empty")).to_have_count(3)
    expect(trace).not_to_contain_text("PUBACK")
    scenario = "bridge"
    page.locator("[data-action=trace]").click()
    expect(trace).to_contain_text("Koneksi rutin dasbor bermasalah")
    assert writes == [("POST", url + "/api/mqtt/59/diagnose", {})] * 4, writes
    scenario = "success"
    writes.clear()
    close.click()
    open_panel()
    start.click()
    expect(start).to_be_disabled()
    expect(status).to_contain_text("3/3 balasan cocok", timeout=15000)
    expect(page.locator("#checkLog li")).to_have_count(3)
    assert page.evaluate("dialog.scrollWidth<=dialog.clientWidth")
    page.screenshot(path="previews/uji-manual.png", animations="disabled")
    with page.expect_download() as report:
        page.locator('[data-action=saveCheck]').click()
    text = report.value.path().read_text()
    assert "ayukost-esp-59" in text and "3/3" in text and "lab.example" not in text
    close.click()
    scenario = "stale"
    open_panel()
    with page.expect_response(lambda r: r.url == url + "/api/mqtt" and bool(stale_reads)):
        start.click()
    expect(status).to_contain_text("Ping 1/3")
    expect(page.locator("#checkLog li")).to_have_count(0)
    expect(page.locator("#benchButtons")).to_have_count(0)
    close.click()
    scenario = "disconnect"
    open_panel()
    start.click()
    expect(status).to_contain_text("Broker terputus")
    expect(page.locator("#benchButtons")).to_have_count(0)
    close.click()
    assert writes == [("POST", url + "/api/mqtt/59/test", {})] * 5, writes
    device.update(kind="esp32", automatic=True, stored_automatic=True, sample=False, warning="",
                  connected=True, online=True, presence="online",
                  board="0123456789ab", bound_board="0123456789ab", control_revision="control-revision",
                  manual_override=False, manual_target=None, manual_sent=False, manual_revision="",
                  manual_remaining=0, manual_ack_at=0)
    page.evaluate("pollDevices()")
    cell.click()
    expect(page.locator("#manualButtons")).to_have_count(1)
    expect(page.locator('[data-action=manualOn]')).to_be_enabled()
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(lambda response: response.url == url + "/api/mqtt/59/manual"
                              and response.request.method == "POST") as accepted:
        page.locator('[data-action=manualOn]').click()
    expect(page.locator("#manualResult")).to_contain_text("Diterima server")
    assert accepted.value.request.post_data_json == {
        "target":True, "duration":300, "control_revision":"control-revision"}
    page.evaluate("pollDevices()")
    expect(page.locator("#manualResult")).to_contain_text("Diterima server")
    expect(page.locator("#deviceStatus")).to_contain_text("Override manual")
    with page.expect_response(lambda response: response.url == url + "/api/mqtt/59/manual"
                              and response.request.method == "DELETE"):
        page.locator('[data-action=manualCancel]').click()
    page.evaluate("pollDevices()")
    expect(page.locator('[data-action=manualCancel]')).to_have_count(0)
    assert writes[-2:] == [
        ("POST", url + "/api/mqtt/59/manual", {"target":True,"duration":300,"control_revision":"control-revision"}),
        ("DELETE", url + "/api/mqtt/59/manual", {"revision":"lease-revision"})]
    close.click()
    page.unroute(pattern, mqtt)
    page.set_viewport_size({"width":1440,"height":980})
    page.evaluate("pollDevices()")


def exercise(browser, url, password, temporary):
    errors = []
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="id-ID")
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(7000)

    def click(key):
        page.locator('[data-action="' + key + '"]:visible').first.click()

    def shot(name):
        page.screenshot(path=f"previews/{name}.png", animations="disabled", full_page=name != "detail")

    page.goto(url)
    expect(page.locator("#loginForm")).to_be_visible()
    expect(page.locator("#login .cover [data-property]")).to_have_text("Ayu Kost")
    expect(page.locator('link[rel=icon][href^="/favicon.ico"]')).to_have_count(1)
    shot("login")
    page.fill("[name=username]", "admin")
    page.fill("[name=password]", password)
    page.click("#loginForm .primary")
    expect(page.locator(".cell.empty")).to_have_count(60)
    expect(page.locator(".cell.empty svg")).to_have_count(60)
    page.click('[data-action=nav][data-id=property]')
    page.fill("#propertyForm [name=name]", "Kos Uji")
    page.click("#propertyForm .primary")
    expect(page.locator("#toast")).to_contain_text("Nama kos disimpan.")
    expect(page.locator("aside [data-property]")).to_have_text("Kos Uji")
    guest = browser.new_page(viewport={"width":360,"height":800})
    guest.goto(url)
    expect(guest).to_have_title("Masuk · Kos Uji")
    expect(guest.locator("#loginForm .brand")).to_have_text("Kos Uji")
    long_name = "<b>Uji</b> " + "A"*89
    page.fill("#propertyForm [name=name]", long_name)
    page.click("#propertyForm .primary")
    expect(page.locator("aside [data-property]")).to_have_text(long_name)
    guest.reload()
    expect(guest.locator("#loginForm .brand")).to_have_text(long_name)
    expect(guest.locator("#loginForm .brand b")).to_have_count(0)
    assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth")
    guest.close()
    page.fill("#propertyForm [name=name]", "Kos Uji")
    page.click("#propertyForm .primary")
    expect(page.locator("aside [data-property]")).to_have_text("Kos Uji")
    page.fill("#locationForm [name=label]", "LANTAI 1")
    page.click("#locationForm .primary")
    expect(page.locator("#locationForm").locator("xpath=..").locator("tbody tr").filter(has_text="LANTAI 1")).to_have_count(10)
    page.click('[data-action=nav][data-id=home]')
    expect(page.locator(".cell .roomLocation")).to_have_count(10)
    expect(page.locator(".cell.empty svg")).to_have_count(60)
    shot("lokasi-kamar")
    page.click('.cell[data-id="1"]')
    page.select_option("#leaseForm [name=room]", "15")
    click("occupant")
    expect(page.locator("#occupantForm [name=room]")).to_have_value("15")
    for key, value in {"tenant":"QA", "phone":"08123", "address":"Kota", "family_name":"QA",
                       "family_phone":"08124", "paid":"1", "grace":"4"}.items():
        page.fill(f"#occupantForm [name={key}]", value)
    page.set_input_files('#occupantForm [name=ktp]', "previews/lokasi-kamar.png")
    page.click("#occupantForm .primary")
    expect(page.locator('.cell.active[data-id="15"]')).to_be_visible()
    expect(page.locator('.cell.empty[data-id="1"]')).to_be_visible()
    page.click('.cell[data-id="15"]')
    # Another operator extends the lease after the dashboard has loaded.
    other = page.request.post(url+"/api/rooms/15/extend", data={"version":2}, headers={"X-AyuKost":"1"})
    assert other.ok, other.status
    click("occupant")
    expect(page.locator("#toast")).to_contain_text("Data kamar telah berubah")
    expect(page.locator("#dialog")).to_be_hidden()
    page.click('.cell[data-id="15"]')
    click("occupant")
    expect(page.locator("#occupantForm [name=paid]")).to_have_value("2")
    expect(page.locator("#occupantForm [name=grace]")).to_have_value("4")
    with page.expect_download() as photo:
        page.locator("#occupantForm a[download]").click()
    assert photo.value.path().read_bytes() == Path("previews/lokasi-kamar.png").read_bytes()
    click("close")
    page.click('.cell[data-id="15"]')
    click("extend")
    page.fill("#renewalAmount", "825000")
    click("paid")
    expect(page.locator("#toast")).to_contain_text("Jatuh tempo baru")
    page.click('.cell[data-id="15"]')
    click("end")
    click("vacate")
    expect(page.locator(".cell.empty")).to_have_count(60)
    page.click('[data-action=nav][data-id=cashflow]')
    expect(page.locator("#cashRows")).to_contain_text("Kamar 15")
    click("cashAdd")
    page.fill("#cashForm [name=amount]", "850000")
    page.fill("#cashForm [name=category]", "Sewa")
    page.click("#cashForm .primary")
    expect(page.locator("#cashRows")).to_contain_text("Sewa")
    for ext in ("xlsx", "pdf"):
        with page.expect_download() as download:
            page.locator(f'a[href*="export.{ext}"]').click()
        assert download.value.suggested_filename.endswith("." + ext)
    shot("cashflow")
    page.fill("#cashFilter [name=start]", "2099-01-01")
    page.fill("#cashFilter [name=end]", "2001-01-01")
    page.click("#cashFilter button")
    expect(page.locator("#toast")).to_contain_text("Tanggal akhir")
    expect(page.locator("#cashRows")).to_contain_text("Sewa")
    page.click('[data-action=nav][data-id=home]')
    click("simulation")
    click("loadSamples")
    expect(page.locator(".cell.active")).to_have_count(44)
    for state in ("active", "grace", "off", "empty"):
        assert page.locator(f".cell.{state} svg").count() == page.locator(f".cell.{state}").count()
    expect(page.locator("#toast")).to_be_hidden(timeout=6000)
    shot("ringkasan")
    page.click('.cell[data-id="8"]')
    shot("detail")
    click("extend")
    click("paid")
    expect(page.locator('.cell.active[data-id="8"]')).to_be_visible()
    page.click('.cell[data-id="6"]')
    page.fill("[name=tenant]", "Uji Penghuni")
    page.fill("[name=grace]", "0")
    page.click("#leaseForm .primary")
    expect(page.locator('.cell.off[data-id="6"]')).to_be_visible()
    click("clearSamples")
    click("clearConfirmed")
    expect(page.locator(".cell.empty")).to_have_count(59)
    page.click('[data-action=nav][data-id=rooms]')
    page.fill("#search", "Uji Penghuni")
    expect(page.locator("tbody tr")).to_have_count(1)
    page.click("tbody tr button")
    click("end")
    click("vacate")
    # Navigation is ignored while the checkout save is refreshing the room list.
    expect(page.locator("#toast")).to_have_text("Sewa diakhiri.")
    expect(page.locator("#roomData .emptyMsg")).to_have_text("Tidak ada kamar yang sesuai.")
    page.click('[data-action=nav][data-id=home]')
    expect(page.locator(".cell.empty")).to_have_count(60)
    click("simulation")
    click("loadSamples")
    expect(page.locator(".cell.active")).to_have_count(44)
    click("theme")
    page.click('[data-action=mode][data-id=dark]')
    page.click('[data-action=palette][data-id=indigo]')
    click("saveTheme")
    expect(page.locator("#toast")).to_be_hidden(timeout=6000)
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-mode", "dark")
    expect(page.locator("html")).to_have_attribute("data-palette", "indigo")
    shot("gelap")
    for width in (1280, 1024, 768, 390, 360):
        page.set_viewport_size({"width":width, "height":860})
        expect(page.locator(".cell")).to_have_count(60)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), width
        if width == 390:
            shot("ponsel")
    click("menu")
    page.click('[data-action=nav][data-id=mqtt]')
    expect(page.locator("#brokerForm")).to_be_visible()
    expect(page.locator("#operationSummary")).to_contain_text("AUTO tersimpan 0")
    expect(page.locator("#deviceLive .cell")).to_have_count(60)
    page.set_viewport_size({"width":1440,"height":980})
    shot("mqtt")
    ota_checks(page)
    presence_checks(page, url)
    manual_checks(page, url)
    page.click('#deviceLive [data-id="60"][data-action="device"]')
    expect(page.locator("#deviceStatus")).to_contain_text("ayukost/v1/60/cmd")
    click("custom")
    expect(page.locator("#customForm")).to_be_visible()
    page.fill("#customForm [name=host]", "wss://room.example:443/mqtt")
    expect(page.locator("#customForm [name=port]")).to_have_value("443")
    page.click("#customForm button.primary")
    expect(page.locator('#deviceLive [data-id="60"].custom')).to_be_visible()
    page.set_viewport_size({"width":390,"height":860})
    page.uncheck("#brokerForm [name=tls]")
    page.fill("#brokerForm [name=host]", "wss://broker.example:443/other")
    expect(page.locator("#brokerForm [name=port]")).to_have_value("443")
    expect(page.locator("#brokerForm [name=tls]")).to_be_checked()
    page.click("#brokerForm button.primary")
    expect(page.locator("#brokerForm .error")).to_contain_text("/mqtt")
    page.fill("#brokerForm [name=host]", "wss://broker.example:443/mqtt")
    page.fill("[name=username]:visible", "tenant-test")
    page.fill("[name=password]:visible", secrets.token_urlsafe(15))
    page.click("#brokerForm button.primary")
    expect(page.locator("#brokerForm [name=password]")).to_have_value("")
    expect(page.locator("#brokerForm [name=host]")).to_have_value("broker.example")
    expect(page.locator("#brokerSummary")).to_contain_text("WSS /mqtt")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    shot("mqtt-wss")
    click("menu")
    page.click('[data-action=nav][data-id=users]')
    click("newUser")
    worker = secrets.token_urlsafe(16)
    page.fill("#newUserForm [name=username]", "pengelola")
    page.fill("#newUserForm [name=password]", worker)
    page.click("#newUserForm .primary")
    expect(page.locator(".user")).to_have_count(2)
    click("resetUser")
    click("doReset")
    code=page.locator(".resetCode").inner_text()
    click("resetDone")
    click("menu")
    click("logout")
    page.fill("#loginForm [name=username]", "pengelola")
    page.fill("#loginForm [name=password]", temporary)
    page.click("#loginForm .primary")
    page.fill("#completeReset [name=code]", code)
    worker=secrets.token_urlsafe(18)
    page.fill("#completeReset [name=new]", worker)
    page.click("#completeReset .primary")
    expect(page.locator("#dialog")).to_be_hidden()
    page.fill("#loginForm [name=username]", "pengelola")
    page.fill("#loginForm [name=password]", worker)
    page.click("#loginForm .primary")
    expect(page.locator(".cell")).to_have_count(60)
    click("menu")
    expect(page.locator("nav [data-id=mqtt]")).to_have_count(0)
    expect(page.locator("nav [data-id=users]")).to_have_count(0)
    expect(page.locator("nav [data-id=ota]")).to_have_count(0)
    click("logout")
    expect(page.locator("#loginForm")).to_be_visible()
    expect(page).to_have_title("Masuk · Kos Uji")
    expect(page.locator("#loginForm p")).to_contain_text("Kos Uji")
    expect(page.locator("#loginForm small")).to_contain_text("Kos Uji")
    assert not errors, errors
    print("Desktop, ponsel, simulasi, transaksi, tema, pencarian dan keluar lulus.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        storage.ROOT = Path(folder)
        password = secrets.token_urlsafe(18)
        storage.init(password)
        storage.migrate()
        temporary=secrets.token_urlsafe(15)
        storage.set_reset_default(temporary)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = str(sock.getsockname()[1])
        env = dict(os.environ, AYUKOST_DATA=folder, AYUKOST_HOSTS="127.0.0.1", AYUKOST_HTTPS="0")
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1",
                                   "--port", port, "--no-proxy-headers"], env=env)
        url = "http://127.0.0.1:" + port
        try:
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError("Server uji gagal")
                try:
                    urllib.request.urlopen(url + "/api/health", timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.15)
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
                try:
                    exercise(browser, url, password, temporary)
                finally:
                    browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)
