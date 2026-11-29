"""Failure injection for session, timer and multi-phone event boundaries."""
import time

from playwright.sync_api import expect

import test_browser as b

pytestmark = b.pytestmark
live = b.live
ctx_factory = b.ctx_factory


def current_state(page):
    status, data = b._api("GET", "/api/v1/team/state", token=page.evaluate("P27T.api.token"))
    assert status == 200
    return data


def open_riddle(page):
    page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)")


def visibility(page, state):
    # Exercise the exact event dispatched by a phone switching apps/locking.
    page.evaluate("""state => {
        Object.defineProperty(document, 'visibilityState', {configurable:true, get:()=>state});
        document.dispatchEvent(new Event('visibilitychange'));
    }""", state)


def test_first_clock_paint_uses_server_time(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-01")
    page.wait_for_timeout(3000)
    fresh, _ = ctx_factory()
    phone = fresh.new_page()
    b.team_login(phone, "TH-01")
    remaining = current_state(phone)["event"]["remaining_seconds"]
    parts = phone.locator("#mission-clock").inner_text().strip().split(":")
    assert abs(sum(int(p) * m for p, m in zip(parts, [3600, 60, 1])) - remaining) <= 2


def test_foreground_recovers_progress_from_other_phone(ctx_factory, live):
    first, _ = ctx_factory()
    second, _ = ctx_factory()
    a, c = first.new_page(), second.new_page()
    b.team_login(a, "TH-02")
    b.team_login(c, "TH-02")
    open_riddle(c)
    visibility(c, "hidden")
    b.scan_token(a, live["tokens"]["TH-02-R1"])
    visibility(c, "visible")
    c.wait_for_function("gameState.currentRiddleIndex === 1", timeout=4000)
    assert c.evaluate("gameState.serverScore") == 20
    expect(c.locator("#screen-3")).to_be_visible()


def test_same_tab_organizer_login_does_not_replace_team_session(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-03")
    b.org_login(page)
    page.goto(b.BASE + "/team")
    page.wait_for_selector("#screen-2:not(.hidden)", timeout=5000)
    assert current_state(page)["team_id"] == "TH-03"
    b.scan_token(page, live["tokens"]["TH-03-R1"])
    assert current_state(page)["score"] == 20


def test_background_pause_remains_frozen_and_labelled(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-04")
    visibility(page, "hidden")
    status, _ = b._api("POST", "/api/v1/organizer/event/pause", {"reason": "background check"}, live["org_token"])
    assert status == 200
    try:
        visibility(page, "visible")
        expect(page.locator("#mission-clock")).to_contain_text("PAUSED", timeout=3000)
        before = page.locator("#mission-clock").inner_text()
        page.wait_for_timeout(2100)
        assert page.locator("#mission-clock").inner_text() == before
    finally:
        b._api("POST", "/api/v1/organizer/event/resume", {"reason": "continue tests"}, live["org_token"])


def test_device_clock_jump_cannot_expire_live_event(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-05")
    page.wait_for_function("P27T.state().serverRemaining")
    page.evaluate("""() => {const now=Date.now; Date.now=()=>now()+86400000;}""")
    page.wait_for_timeout(1600)
    assert page.evaluate("gameState.timeExpired") is False
    expect(page.locator("#timeout-modal")).to_be_hidden()


def test_lost_clue_response_retry_preserves_one_penalty(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-06")
    open_riddle(page)
    calls = []

    def lose_first(route):
        calls.append(route.request.headers.get("idempotency-key"))
        if len(calls) == 1:
            assert route.fetch().status == 200
            route.abort()
        else:
            route.continue_()

    page.route("**/api/v1/team/clues/reveal", lose_first)
    page.click("#clue-btn-1")
    page.click("#clue-confirm-proceed-btn")
    expect(page.locator("#hud-toast-message")).to_contain_text("no response")
    page.click("#clue-btn-1")
    page.click("#clue-confirm-proceed-btn")
    expect(page.locator("#clue-deduction-text")).to_contain_text("-2")
    b.scan_token(page, live["tokens"]["TH-06-R1"])
    assert current_state(page)["score"] == 18


def test_ended_event_while_backgrounded_blocks_current_screen(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-07")
    open_riddle(page)
    visibility(page, "hidden")
    status, _ = b._api("POST", "/api/v1/organizer/event/end", {"reason": "background expiry"}, live["org_token"])
    assert status == 200
    try:
        visibility(page, "visible")
        expect(page.locator("#timeout-modal")).to_be_visible(timeout=4000)
        assert page.evaluate("gameState.timeExpired")
    finally:
        b._api("POST", "/api/v1/organizer/event/restart", {"reason": "restore test event", "confirm": True}, live["org_token"])


def test_process_crash_recovers_progress_timer_and_organizer_socket(ctx_factory, live):
    ctx, errors = ctx_factory()
    phone = ctx.new_page()
    b.team_login(phone, "TH-08")
    b.scan_token(phone, live["tokens"]["TH-08-R1"])
    before = current_state(phone)
    admin_ctx, _ = ctx_factory()
    admin = admin_ctx.new_page()
    b.org_login(admin)
    received = []
    admin.on("websocket", lambda ws: ws.on("framereceived", lambda frame: received.append(frame)))
    live["restart_server"]()
    after = current_state(phone)
    assert after["current_seq"] == before["current_seq"] == 2
    assert after["score"] == before["score"] == 20
    assert after["event"]["remaining_seconds"] <= before["event"]["remaining_seconds"]
    phone.click("#verify-proceed-btn")
    phone.wait_for_selector("#screen-3:not(.hidden)")
    b.scan_token(phone, live["tokens"]["TH-08-R2"])
    expect(admin.locator("#marker-TH-08")).to_have_attribute("aria-label", __import__('re').compile("Last Verified Checkpoint: R2"), timeout=20000)
    admin.wait_for_function("P27O.lastSyncMs() > 0")
    assert received, "organizer did not reconnect its WebSocket after process crash"
    assert not [e for e in errors if e.startswith("pageerror")]


def test_reconnect_after_first_login_refreshes_progress(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-01")
    open_riddle(page)
    ctx.set_offline(True)
    status, auth = b._api("POST", "/api/v1/auth/team/login", {"team_id": "TH-01", "pin": b.TEAM_PIN})
    assert status == 200
    status, _ = b._api("POST", "/api/v1/team/checkpoints/verify", {"token": live["tokens"]["TH-01-R1"]}, auth["session_token"])
    assert status == 200
    ctx.set_offline(False)
    page.wait_for_function("gameState.currentRiddleIndex === 1", timeout=5000)
    assert page.evaluate("gameState.serverScore") == 20


def test_shared_checkpoint_labels_are_distinct_and_clickable(ctx_factory, live):
    ctx, _ = ctx_factory(viewport={"width": 1440, "height": 1000})
    page = ctx.new_page()
    b.org_login(page)
    # Finish R1 for teams that have not yet reached it in this module.
    for i in range(1, 9):
        tid = f"TH-{i:02d}"
        _, auth = b._api("POST", "/api/v1/auth/team/login", {"team_id": tid, "pin": b.TEAM_PIN})
        token = auth["session_token"]
        _, s = b._api("GET", "/api/v1/team/state", token=token)
        if s["current_seq"] == 1:
            assert b._api("POST", "/api/v1/team/checkpoints/verify", {"token": live["tokens"][f"{tid}-R1"]}, token)[0] == 200
    expect(page.locator(".team-marker-pin")).to_have_count(8)
    labels = page.locator("[data-team-label]")
    expect(labels).to_have_count(8)
    boxes = [labels.nth(i).bounding_box() for i in range(8)]
    for i, a in enumerate(boxes):
        for b_box in boxes[i+1:]:
            assert a["x"] + a["width"] <= b_box["x"] or b_box["x"] + b_box["width"] <= a["x"] or a["y"] + a["height"] <= b_box["y"] or b_box["y"] + b_box["height"] <= a["y"]
    for i in range(1, 9):
        tid = f"TH-{i:02d}"
        page.locator(f'[data-team-label="{tid}"]').click()
        assert page.evaluate("MC.selectedTeam") == tid
    from pathlib import Path
    out = Path(__file__).parent / "_artifacts"
    out.mkdir(exist_ok=True)
    page.screenshot(path=str(out / "separated-checkpoint-labels.png"), full_page=True)
