"""Phase 5A: real-browser tests (Playwright Chromium vs live backend).

Representative scope: one full team journey + spot checks + both viewports.
Skipped cleanly when no browser is installed. Screenshots on failure land in
tests/_artifacts/ (gitignored). Camera/GPS on physical devices are NOT tested
here — desktop covers the manual-token fallback path instead.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import socket
import sqlite3
import tempfile
import time
import urllib.request

import pytest

from playwright.sync_api import expect

pytestmark = pytest.mark.browser

ROOT = os.path.join(os.path.dirname(__file__), "..")
PY = os.path.join(ROOT, ".venv", "bin", "python")
DB = os.path.abspath(os.path.join(os.path.dirname(__file__), "p27_browser.db"))
PORT = 8137
BASE = f"http://127.0.0.1:{PORT}"
TEAM_PIN = "BrowserPin1!"
ORG_PW = "BrowserCmd1!"


def _api(method, path, body=None, token=None, role="team"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, None


def _wait_health():
    for _ in range(60):
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=3) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("backend did not start")


@pytest.fixture(scope="module")
def live():
    global DB, PORT, BASE
    previous = DB, PORT, BASE
    directory = tempfile.TemporaryDirectory(prefix="p27-browser-")
    DB = os.path.join(directory.name, "browser.db")
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        PORT = port_socket.getsockname()[1]
    BASE = f"http://127.0.0.1:{PORT}"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{DB}",
           "JWT_SECRET": "browser-test-secret-long-enough",
           "QR_PEPPER": "browser-pepper",
           "RATE_LOGIN": "100000", "RATE_VERIFY": "100000", "RATE_CLUE": "100000"}
    r = subprocess.run([PY, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    r = subprocess.run([PY, "scripts/seed.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    # deterministic team PINs (test-only)
    setup = (
        "from app.core.db import SessionLocal; from app.core.security import hash_pin;"
        "from app.models import Organizer, Team; db=SessionLocal();"
        f"[setattr(db.get(Team, t), 'pin_hash', hash_pin('{TEAM_PIN}')) for t in "
        "['TH-01','TH-02','TH-03','TH-04','TH-05','TH-06','TH-07','TH-08']];"
        f"o=db.get(Organizer,'commander'); o.pin_hash=hash_pin('{ORG_PW}');"
        "db.commit()"
    )
    r = subprocess.run([PY, "-c", setup], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    srv = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(PORT), "--log-level", "error"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def restart_server():
        nonlocal srv
        srv.kill()  # abrupt process failure, not graceful connection disposal
        srv.wait(timeout=10)
        srv = subprocess.Popen(
            [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(PORT), "--log-level", "error"],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _wait_health()
    try:
        _wait_health()
        # Pull QR plaintexts while the event is still scheduled.
        s, org = _api("POST", "/api/v1/auth/organizer/login",
                      {"organizer_id": "commander", "password": ORG_PW})
        assert s == 200, org
        otok = org["session_token"]
        s, exp = _api("POST", "/api/v1/organizer/qr/export", token=otok)
        assert s == 200, exp
        tokens = {i["team_puzzle_id"]: i["qr_token"] for i in exp["items"]}
        assert len(tokens) == 40, len(tokens)
        yield {"org_token": otok, "tokens": tokens, "restart_server": restart_server}
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:
            srv.kill()
            srv.wait(timeout=10)
        DB, PORT, BASE = previous
        directory.cleanup()


@pytest.fixture()
def ctx_factory(live, request):
    from playwright.sync_api import sync_playwright
    # Browser cases share a fixture database, but each case starts with free
    # login slots. Within a case, closing a tab still leaves its session active.
    with sqlite3.connect(DB) as connection:
        connection.execute("UPDATE team_sessions SET revoked = 1")
    if request.node.name != "test_browser_organizer_starts_scheduled_hunt":
        status, _ = _api("POST", "/api/v1/organizer/event/start",
                         {"reason": "browser tests"}, token=live["org_token"])
        assert status in (200, 409)
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
    except Exception as e:
        pytest.skip(f"no browser available: {e}")
    contexts = []

    def make(**kw):
        ctx = browser.new_context(**kw)
        errors = []
        ctx.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        ctx.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
               if m.type == "error" else None)
        contexts.append((ctx, errors))
        return ctx, errors
    yield make
    for ctx, _ in contexts:
        try:
            ctx.close()
        except Exception:
            pass
    try:
        browser.close()
    except Exception:
        pass
    pw.stop()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    setattr(item, "rep_" + rep.when, rep)


@pytest.fixture()
def shot(request, ctx_factory, live):
    ctx, errors = ctx_factory(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    yield page, errors, live
    rep = getattr(request.node, "rep_call", None)
    if rep and rep.failed:
        os.makedirs(os.path.join(ROOT, "tests", "_artifacts"), exist_ok=True)
        try:
            page.screenshot(path=os.path.join(
                ROOT, "tests", "_artifacts", request.node.name + ".png"))
        except Exception:
            pass
    try:
        page.close()
    except Exception:
        pass


def team_login(page, tid, pin=TEAM_PIN):
    page.goto(BASE + "/team")
    page.fill("#input-team-id", tid)
    page.fill("#input-team-pin", pin)
    page.click("#login-btn-label >> xpath=ancestor::button")
    page.wait_for_selector("#screen-2:not(.hidden)", timeout=15000)
    assert tid in page.text_content("#hud-team-tag")


def org_login(page):
    page.goto(BASE + "/organizer")
    page.wait_for_selector("#mc-login-overlay:not(.hidden)", timeout=15000)
    page.fill("#mc-org-id", "commander")
    page.fill("#mc-org-pw", ORG_PW)
    page.click("#mc-login-btn")
    page.wait_for_selector("#mc-login-overlay", state="hidden", timeout=15000)
    # overlay hides on login response; dashboard data arrives via syncAll after
    page.wait_for_function("window.P27O && window.P27O.lastSyncMs() > 0", timeout=25000)


def scan_token(page, token):
    """Drive PROCEED → SCAN CHECKPOINT → manual fallback → VERIFY → verified."""
    if not page.locator("#screen-3:not(.hidden)").is_visible():
        page.get_by_text("PROCEED", exact=False).first.click()
        page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    page.get_by_text("SCAN CHECKPOINT", exact=False).first.click()
    page.wait_for_selector("#screen-4:not(.hidden)", timeout=15000)
    page.wait_for_selector("#manual-qr-fallback:not(.hidden)", timeout=20000)
    page.fill("#manual-qr-input", token)
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    page.wait_for_selector("#screen-5:not(.hidden)", timeout=15000)


def test_browser_organizer_starts_scheduled_hunt(shot):
    page, errors, live = shot
    team_ctx = page.context.browser.new_context(viewport={"width": 360, "height": 740})
    phone = team_ctx.new_page()
    phone.goto(BASE + "/team")
    phone.fill("#input-team-id", "TH-04")
    phone.fill("#input-team-pin", TEAM_PIN)
    phone.click("#login-btn-label >> xpath=ancestor::button")
    expect(phone.locator("#screen-lobby")).to_be_visible(timeout=15000)
    expect(phone.locator("#screen-2")).to_be_hidden()
    org_login(page)
    page.click("#nav-settings")
    expect(page.locator("#timerToggleBtn")).to_have_text("START HUNT")
    with page.expect_response("**/api/v1/organizer/event/start") as started:
        page.click("#timerToggleBtn")
    assert started.value.status == 200
    expect(page.locator("#timerToggleBtn")).to_have_text("PAUSE")
    expect(phone.locator("#screen-2")).to_be_visible(timeout=12000)
    phone.wait_for_function("document.querySelector('#mission-clock').textContent.trim() !== '02:00:00'", timeout=5000)
    phone.locator("#mission-continue-btn").scroll_into_view_if_needed()
    assert phone.locator("#mission-continue-btn").evaluate("el => el.scrollHeight <= el.clientHeight + 1")
    expect(phone.locator("#dash-riddle-title")).to_be_visible()
    output = Path(ROOT) / "tests" / "_artifacts" / "scheduled-start-mobile.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    phone.screenshot(path=str(output))
    team_ctx.close()


def test_browser_switches_between_checkpoint_and_live_locations(shot):
    from datetime import datetime, timedelta, timezone

    page, _, live = shot
    base = {"latitude": 22.63025, "longitude": 88.35335, "accuracy": 9}
    team = page.context.browser.new_context(geolocation=base, permissions=["geolocation"])
    phone = team.new_page()
    try:
        org_login(page)
        page.get_by_role("button", name="Current Location").click()
        expect(page.locator("#campus-map-status")).to_contain_text("0/8 live")
        team_login(phone, "TH-01")
        expect(page.locator("#marker-TH-01")).to_have_count(0)
        with phone.expect_response("**/api/v1/team/location") as reported:
            phone.get_by_role("button", name="Share location").click()
        assert reported.value.status == 200
        pin = page.locator("#marker-TH-01")
        expect(pin).to_have_attribute("data-location-status", "live")
        live_left = pin.evaluate("(el) => parseFloat(el.style.left)")

        # The other seven team sessions post through the API while the map stays open.
        for index in range(2, 9):
            team_id = f"TH-{index:02d}"
            code, auth = _api("POST", "/api/v1/auth/team/login",
                              {"team_id": team_id, "pin": TEAM_PIN})
            assert code == 200
            age = 120 if index == 8 else 1
            code, _ = _api("POST", "/api/v1/team/location", {
                "lat": base["latitude"] - index * .00008,
                "lng": base["longitude"] + index * .00005,
                "accuracy_m": 12,
                "reported_at": (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(),
            }, token=auth["session_token"])
            assert code == 200
        expect(page.locator(".team-marker-pin")).to_have_count(8)
        expect(page.locator("#marker-TH-08")).to_have_attribute("data-location-status", "stale")
        expect(page.locator("#campus-map-status")).to_contain_text("7/8 live · 1 last seen")

        phone.get_by_role("button", name="Stop sharing").click()
        expect(phone.get_by_role("button", name="Share location")).to_have_attribute("aria-pressed", "false")
        # A second fix moves the same pin, with no QR scan involved.
        team.set_geolocation({**base, "longitude": 88.35365})
        with phone.expect_response("**/api/v1/team/location") as moved:
            phone.get_by_role("button", name="Share location").click()
        assert moved.value.status == 200
        page.wait_for_function(
            "(prev) => parseFloat(document.querySelector('#marker-TH-01').style.left) > prev + 5",
            arg=live_left,
        )
        page.get_by_role("button", name="Last Checkpoint Location").click()
        expect(page.locator(".team-marker-pin")).to_have_count(0)
        # Use a separate team so the full TH-01 browser journey still starts at R1.
        code, auth = _api("POST", "/api/v1/auth/team/login", {"team_id": "TH-06", "pin": TEAM_PIN})
        assert code == 200
        code, _ = _api("POST", "/api/v1/team/checkpoints/verify",
                       {"token": live["tokens"]["TH-06-R1"]}, token=auth["session_token"])
        assert code == 200
        expect(page.locator("#marker-TH-06")).to_have_attribute("data-location-status", "checkpoint")
        expect(page.locator("#marker-TH-06")).to_have_attribute("aria-label", re.compile("Last Verified Checkpoint: R1"))
        expect(page.locator("#campus-map-status")).to_contain_text("1/8 teams with a verified checkpoint")
    finally:
        team.close()


def test_browser_team_login(shot):
    page, errors, live = shot
    team_login(page, "TH-05")
    expect(page.locator("#mission-clock")).to_have_text(re.compile(r"^01:5\d:\d\d$"))
    assert not [e for e in errors if "pageerror" in e]


def test_browser_team_access_revoke_and_rotate(shot):
    page, errors, live = shot
    org_login(page)
    phone_context = page.context.browser.new_context(viewport={"width": 390, "height": 800})
    phone = phone_context.new_page()
    team_login(phone, "TH-08")
    first = {"session_token": phone.evaluate("window.P27T.api.token")}
    second_status, second = _api("POST", "/api/v1/auth/team/login",
                                 {"team_id": "TH-08", "pin": TEAM_PIN})
    assert second_status == 200
    page.click("#nav-teams")
    page.click("#team-access-button")
    page.select_option("#team-access-select", "TH-08")
    expect(page.locator("#team-access-status")).to_have_text("2 / 2 active devices")
    page.fill("#team-access-reason", "browser rehearsal")
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#team-access-sessions button").nth(0).click()
    expect(page.locator("#team-access-status")).to_have_text("1 / 2 active devices")
    assert _api("GET", "/api/v1/auth/team/me", token=first["session_token"])[0] == 401
    assert _api("GET", "/api/v1/auth/team/me", token=second["session_token"])[0] == 200
    expect(phone.locator("#screen-1")).to_be_visible(timeout=22000)
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_text("Generate new PIN and sign out all").click()
    expect(page.locator("#team-access-new-pin")).to_be_visible()
    new_pin = re.search(r"New PIN for TH-08: ([A-Z0-9]+)",
                        page.locator("#team-access-new-pin").inner_text()).group(1)
    assert len(new_pin) == 6
    assert _api("GET", "/api/v1/auth/team/me", token=second["session_token"])[0] == 401
    assert _api("POST", "/api/v1/auth/team/login",
                {"team_id": "TH-08", "pin": TEAM_PIN})[0] == 401
    assert _api("POST", "/api/v1/auth/team/login",
                {"team_id": "TH-08", "pin": new_pin})[0] == 200
    assert not [e for e in errors if "pageerror" in e]
    phone_context.close()


def test_browser_full_journey_r1_to_r5(shot):
    page, errors, live = shot
    team_login(page, "TH-01")
    for seq in range(1, 6):
        scan_token(page, live["tokens"][f"TH-01-R{seq}"])
        label = page.text_content("#verify-btn-label")
        if seq < 5:
            assert "NEXT RIDDLE" in label
            page.click("#verify-proceed-btn")
            page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
        else:
            assert "TREASURE FOUND" in label
            page.click("#verify-proceed-btn")
            page.wait_for_selector("#screen-6:not(.hidden)", timeout=15000)
    expect(page.locator("#final-score-value")).to_have_text("100", timeout=15000)
    assert not [e for e in errors if "pageerror" in e]


def test_browser_clue_penalty(shot):
    page, errors, live = shot
    team_login(page, "TH-02")
    page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    page.click("#clue-btn-1")
    page.wait_for_selector("#clue-confirm-modal:not(.hidden)", timeout=10000)
    page.click("#clue-confirm-proceed-btn")
    page.wait_for_selector("#clue-confirm-modal", state="hidden", timeout=10000)
    expect(page.locator("#clue-deduction-text")).to_contain_text("-2", timeout=15000)
    scan_token(page, live["tokens"]["TH-02-R1"])
    expect(page.locator("#verify-awarded-marks")).to_contain_text("18", timeout=15000)


def test_mobile_revealed_clues_scroll_without_clipping_riddle(ctx_factory, live):
    ctx, errors = ctx_factory(viewport={"width": 360, "height": 740})
    page = ctx.new_page()
    team_login(page, "TH-04")
    scan_token(page, live["tokens"]["TH-04-R1"])
    page.click("#verify-proceed-btn")
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    for n in (1, 2):
        page.click(f"#clue-btn-{n}")
        page.wait_for_selector("#clue-confirm-modal:not(.hidden)")
        with page.expect_response("**/api/v1/team/clues/reveal") as response:
            page.click("#clue-confirm-proceed-btn")
        assert response.value.status == 200, response.value.text()
    expect(page.locator("#revealed-clue-content")).to_contain_text("CLUE 02")

    metrics = page.evaluate("""() => {
        const view = document.querySelector('#screen-3').parentElement;
        const card = document.querySelector('#screen-3 > .hud-panel');
        const text = document.querySelector('#screen-riddle-text');
        view.scrollTop = 0;
        return {viewHeight: view.clientHeight, contentHeight: view.scrollHeight,
                cardHeight: card.clientHeight, cardContentHeight: card.scrollHeight,
                riddleBottom: text.getBoundingClientRect().bottom,
                viewBottom: view.getBoundingClientRect().bottom,
                overflowY: getComputedStyle(view).overflowY,
                scrollbarWidth: getComputedStyle(view).scrollbarWidth};
    }""")
    assert metrics["contentHeight"] > metrics["viewHeight"] + 50, metrics
    assert metrics["cardContentHeight"] <= metrics["cardHeight"] + 4, metrics
    assert metrics["riddleBottom"] <= metrics["viewBottom"] + 1, metrics
    assert metrics["overflowY"] == "auto" and metrics["scrollbarWidth"] != "none", metrics
    box = page.locator("#team-content-scroll").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.wheel(0, 350)
    page.wait_for_function("document.querySelector('#team-content-scroll').scrollTop > 0")
    page.evaluate("document.querySelector('#screen-3').parentElement.scrollTop = 9999")
    bottom = page.evaluate("""() => ({
        button: document.querySelector('#screen-3 button[onclick="goToScreen(4)"]').getBoundingClientRect().bottom,
        view: document.querySelector('#screen-3').parentElement.getBoundingClientRect().bottom
    })""")
    assert bottom["button"] <= bottom["view"] + 1, bottom
    assert not [e for e in errors if "pageerror" in e]


def test_browser_clue_order_after_cookie_only_recovery(shot):
    page, errors, live = shot
    team_login(page, "TH-07")
    page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    expect(page.locator("#clue-btn-1")).to_be_enabled()
    expect(page.locator("#clue-btn-2")).to_be_disabled()
    expect(page.locator("#clue-btn-3")).to_be_disabled()

    # A browser tab can lose sessionStorage while its httpOnly cookie survives.
    page.evaluate("sessionStorage.clear()")
    page.reload()
    page.wait_for_function("window.P27T && P27T.state().lastSyncMs > 0")
    if not page.locator("#screen-3:not(.hidden)").is_visible():
        page.get_by_text("PROCEED", exact=False).first.click()
        page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    for n, deduction in ((1, 2), (2, 5), (3, 10)):
        expect(page.locator(f"#clue-btn-{n}")).to_be_enabled()
        page.click(f"#clue-btn-{n}")
        page.wait_for_selector("#clue-confirm-modal:not(.hidden)")
        with page.expect_response("**/api/v1/team/clues/reveal") as response:
            page.click("#clue-confirm-proceed-btn")
        assert response.value.status == 200, response.value.text()
        expect(page.locator("#clue-deduction-text")).to_contain_text(f"-{deduction}")
        if n < 3:
            expect(page.locator(f"#clue-btn-{n + 1}")).to_be_enabled()
    scan_token(page, live["tokens"]["TH-07-R1"])
    expect(page.locator("#verify-awarded-marks")).to_contain_text("10", timeout=15000)
    assert not [e for e in errors if "pageerror" in e]


def test_browser_rejections(shot):
    page, errors, live = shot
    team_login(page, "TH-03")
    before = page.text_content("#dash-total-score")
    # invalid token
    page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    page.get_by_text("SCAN CHECKPOINT", exact=False).first.click()
    page.wait_for_selector("#manual-qr-fallback:not(.hidden)", timeout=20000)
    page.fill("#manual-qr-input", "P27-NONSENSE")
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    # failure path updates the scanner feedback box; only then is score final
    expect(page.locator("#scanner-feedback-text")).not_to_be_empty(timeout=15000)
    page.wait_for_timeout(1500)  # settle: no late success may arrive
    assert page.text_content("#dash-total-score") == before
    # out-of-order R3 while R1 pending
    page.fill("#manual-qr-input", live["tokens"]["TH-03-R3"])
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    page.wait_for_timeout(2500)  # settle: server roundtrip must not change score
    assert page.text_content("#dash-total-score") == before
    # valid then duplicate
    page.fill("#manual-qr-input", live["tokens"]["TH-03-R1"])
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    page.wait_for_selector("#screen-5:not(.hidden)", timeout=15000)
    page.click("#verify-proceed-btn")
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    mid = page.text_content("#dash-total-score")
    assert mid != before


def test_browser_organizer_edit_roundtrip(shot):
    page, errors, live = shot
    org_login(page)
    page.click("#nav-riddles")
    page.get_by_text("TEAM 5 — TH-05", exact=True).click()
    card = page.locator("#riddle-grid > div").first
    card.get_by_text("EDIT", exact=True).click()
    page.wait_for_selector("#modal-editor:not(.hidden)", timeout=10000)
    page.fill("#ed-question", "BROWSER-EDITED TH05 R1")
    before_sync = page.evaluate("window.P27O.lastSyncMs()")
    page.click("#editor-save-btn")
    page.wait_for_selector("#modal-editor", state="hidden", timeout=15000)
    # editor saves locally, pushes PUTs, then debounced server sync reconciles
    page.wait_for_function(
        "(prev) => window.P27O && window.P27O.lastSyncMs() > prev",
        arg=before_sync, timeout=25000)
    page.reload()
    org_login(page)
    page.click("#nav-riddles")
    page.get_by_text("TEAM 5 — TH-05", exact=True).click()
    expect(page.locator("#riddle-grid")).to_contain_text(
        "BROWSER-EDITED TH05 R1", timeout=15000)


def test_browser_team_sees_organizer_edit(shot):
    page, errors, live = shot
    team_login(page, "TH-05")
    page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    expect(page.locator("#screen-riddle-text")).to_contain_text(
        "BROWSER-EDITED TH05 R1", timeout=15000)


def test_browser_dashboard_reconnect_and_leaderboard(shot):
    page, errors, live = shot
    org_login(page)
    page.click("#nav-teams")
    expect(page.locator("#view-teams")).to_contain_text("TH-08", timeout=15000)
    page.click("#nav-leaderboard")
    expect(page.locator("#view-leaderboard")).to_contain_text("TH-01", timeout=15000)
    page.reload()  # reconnect path: snapshot recovery
    org_login(page)
    page.click("#nav-leaderboard")
    expect(page.locator("#view-leaderboard")).to_contain_text("TH-01", timeout=15000)
    page.click("#nav-audit")
    expect(page.locator("#view-audit")).to_contain_text("VERIFY", timeout=15000)


def test_browser_offline_then_recover(shot):
    page, errors, live = shot
    ctx = page.context
    team_login(page, "TH-07")
    before = page.text_content("#dash-total-score")
    ctx.set_offline(True)
    try:
        page.get_by_text("PROCEED", exact=False).first.click()
        page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
        page.get_by_text("SCAN CHECKPOINT", exact=False).first.click()
        page.wait_for_selector("#manual-qr-fallback:not(.hidden)", timeout=20000)
        page.fill("#manual-qr-input", live["tokens"]["TH-07-R1"])
        page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
        # honest failure: feedback box updates AND an OFFLINE toast appears
        expect(page.locator("#scanner-feedback-text")).not_to_be_empty(timeout=20000)
        expect(page.locator("#hud-toast-message")).to_contain_text("OFFLINE", timeout=20000)
        assert page.text_content("#dash-total-score") == before
    finally:
        ctx.set_offline(False)
    page.wait_for_timeout(500)
    page.fill("#manual-qr-input", live["tokens"]["TH-07-R1"])
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    page.wait_for_selector("#screen-5:not(.hidden)", timeout=20000)


def test_browser_scan_response_lost_reuses_key(shot):
    page, errors, live = shot
    team_login(page, "TH-07")
    token = page.evaluate("window.P27T.api.token")
    _, state = _api("GET", "/api/v1/team/state", token=token)
    if state["current_seq"] == 1:
        status, _ = _api("POST", "/api/v1/team/checkpoints/verify",
                         {"token": live["tokens"]["TH-07-R1"]}, token=token)
        assert status == 200
        page.reload()
        page.wait_for_selector("#screen-2:not(.hidden)")
    page.get_by_text("PROCEED", exact=False).first.click()
    page.get_by_text("SCAN CHECKPOINT", exact=False).first.click()
    page.wait_for_selector("#manual-qr-fallback:not(.hidden)")
    keys = []

    def lose_first_response(route):
        keys.append(route.request.headers["idempotency-key"])
        if len(keys) == 1:
            assert route.fetch().status == 200
            route.abort()
        else:
            route.continue_()

    page.route("**/api/v1/team/checkpoints/verify", lose_first_response)
    scan = page.locator("#manual-qr-fallback")
    page.fill("#manual-qr-input", live["tokens"]["TH-07-R2"])
    scan.get_by_text("VERIFY", exact=True).click()
    expect(page.locator("#scanner-feedback-text")).to_contain_text("SCAN STATUS UNKNOWN")
    page.wait_for_function("!isScanProcessing")
    scan.get_by_text("VERIFY", exact=True).click()
    page.wait_for_selector("#screen-5:not(.hidden)")
    assert len(keys) == 2 and keys[0] == keys[1]
    expect(page.locator("#verified-screen-score")).to_have_text("40")


def test_browser_pause_resume(shot):
    page, errors, live = shot
    org_login(page)
    page.click("#nav-settings")
    page.click("#timerToggleBtn")  # pause
    expect(page.locator("#timerToggleBtn")).to_have_text("RESUME", timeout=15000)
    team_login(page, "TH-08")
    before = page.text_content("#dash-total-score")
    page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    page.get_by_text("SCAN CHECKPOINT", exact=False).first.click()
    page.wait_for_selector("#manual-qr-fallback:not(.hidden)", timeout=20000)
    page.fill("#manual-qr-input", live["tokens"]["TH-08-R1"])
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    # pause confirmation is server-side; settle for the roundtrip, no success may arrive
    expect(page.locator("#scanner-feedback-text")).not_to_be_empty(timeout=15000)
    page.wait_for_timeout(2000)
    assert page.text_content("#dash-total-score") == before  # rejected while paused
    page.bring_to_front()
    # resume via second page in same context (organizer session cookie shared)
    admin = page.context.new_page()
    admin.goto(BASE + "/organizer")
    admin.wait_for_selector("#mc-login-overlay:not(.hidden)", timeout=15000)
    admin.fill("#mc-org-id", "commander")
    admin.fill("#mc-org-pw", ORG_PW)
    admin.click("#mc-login-btn")
    admin.wait_for_selector("#mc-login-overlay", state="hidden", timeout=15000)
    admin.wait_for_function("window.P27O && window.P27O.lastSyncMs() > 0", timeout=25000)
    admin.click("#nav-settings")
    admin.click("#timerToggleBtn")  # resume
    expect(admin.locator("#timerToggleBtn")).to_have_text("PAUSE", timeout=15000)
    page.bring_to_front()
    page.fill("#manual-qr-input", live["tokens"]["TH-08-R1"])
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    page.wait_for_selector("#screen-5:not(.hidden)", timeout=20000)
    admin.close()


def test_browser_manual_verify_and_audit(shot):
    page, errors, live = shot
    org_login(page)
    page.click("#nav-teams")
    page.locator("#view-teams").get_by_text("VERIFY", exact=False).first.click()
    page.wait_for_selector("#modal-editor:not(.hidden)", timeout=10000)
    page.select_option("#ed-team", "TH-04")
    page.select_option("#ed-seq", "1")
    page.fill("#ed-reason", "browser judge ruling")
    page.check("#ed-confirm")
    before_sync = page.evaluate("window.P27O.lastSyncMs()")
    page.click("#editor-save-btn")
    page.wait_for_selector("#modal-editor", state="hidden", timeout=15000)
    page.wait_for_function(
        "(prev) => window.P27O && window.P27O.lastSyncMs() > prev",
        arg=before_sync, timeout=25000)
    page.click("#nav-audit")
    expect(page.locator("#view-audit")).to_contain_text("MANUAL_VERIFY", timeout=15000)


def test_browser_viewports_and_console(shot):
    page, errors, live = shot
    team_login(page, "TH-06")
    assert page.locator("#screen-2").is_visible()
    org_login(page)
    assert page.locator("#view-overview").is_visible()
    assert not [e for e in errors if e.startswith("pageerror")], errors[:3]


def test_browser_mobile_viewport(shot):
    page, errors, live = shot
    page.set_viewport_size({"width": 390, "height": 844})
    team_login(page, "TH-06")
    assert page.locator("#screen-2").is_visible()
    page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)", timeout=15000)
    assert not [e for e in errors if e.startswith("pageerror")], errors[:3]
