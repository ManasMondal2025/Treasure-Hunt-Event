"""Browser recovery against a live server, with fresh independent phone sessions.

Reuse the existing isolated browser fixtures; never mutate a production database.
"""
from pathlib import Path
import re
import sqlite3
import time

from playwright.sync_api import expect

import test_browser as b

pytestmark = b.pytestmark
live = b.live
ctx_factory = b.ctx_factory


def state(page):
    token = page.evaluate("P27T.api.token")
    status, result = b._api("GET", "/api/v1/team/state", token=token)
    assert status == 200
    return result


def advance(page, live, team, seq):
    b.scan_token(page, live["tokens"][f"{team}-R{seq}"])
    page.click("#verify-proceed-btn")
    page.wait_for_selector("#screen-6:not(.hidden)" if seq == 5 else "#screen-3:not(.hidden)")


def reveal_first_clue(page):
    page.click("#clue-btn-1")
    page.wait_for_selector("#clue-confirm-modal:not(.hidden)")
    with page.expect_response("**/api/v1/team/clues/reveal") as response:
        page.click("#clue-confirm-proceed-btn")
    assert response.value.status == 200
    expect(page.locator("#clue-deduction-text")).to_contain_text("-2")


def snapshot(s):
    return {key: s[key] for key in ("team_id", "current_seq", "score", "finished", "puzzles", "last_verified", "r5_completed_at")}


def screenshot(page, name):
    directory = Path(__file__).parent / "_artifacts" / "recovery"
    directory.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(directory / (name + ".png")), full_page=True)


def test_close_browser_fresh_login_preserves_progress_clues_and_elapsed_time(ctx_factory, live):
    ctx, errors = ctx_factory(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    b.team_login(page, "TH-01")
    page.get_by_text("PROCEED", exact=False).first.click()
    reveal_first_clue(page)
    advance(page, live, "TH-01", 1)
    reveal_first_clue(page)
    advance(page, live, "TH-01", 2)
    before = state(page)
    assert before["current_seq"] == 3 and before["score"] == 36
    ctx.close()  # destroys cookies, sessionStorage, localStorage and every tab

    fresh, fresh_errors = ctx_factory(viewport={"width": 390, "height": 844})
    reopened = fresh.new_page()
    reopened.wait_for_timeout(3500)  # real time passes while the team app is closed
    b.team_login(reopened, "TH-01")
    after = state(reopened)
    assert snapshot(after) == snapshot(before)
    assert after["event"]["remaining_seconds"] <= before["event"]["remaining_seconds"] - 3
    expect(reopened.locator("#dash-total-score")).to_contain_text("36")
    reopened.get_by_text("PROCEED", exact=False).first.click()
    reopened.wait_for_selector("#screen-3:not(.hidden)")
    assert reopened.evaluate("gameState.currentRiddleIndex") == 2
    assert reopened.evaluate("gameState.riddleStates[1].cluesUsed") == [1]
    assert reopened.evaluate("gameState.riddleStates[2].cluesUsed") == [1]
    reopened.wait_for_function("P27T.state().serverRemaining && P27T.state().serverRemaining.status === 'running'")
    expect(reopened.locator("#mission-clock")).to_have_text(re.compile(r"\d\d:\d\d:\d\d"))
    initial_clock = reopened.locator("#mission-clock").inner_text()
    corrected_at = time.monotonic()
    reopened.wait_for_function("""() => {
        const p = document.querySelector('#mission-clock').textContent.split(':').map(Number);
        const base = P27T.state().serverRemaining;
        const remaining = base.sec - Math.floor((Date.now() - base.at) / 1000);
        return p.length === 3 && Math.abs(p[0]*3600 + p[1]*60 + p[2] - remaining) <= 2;
    }""", timeout=3000)
    print(f"Initial reopened clock {initial_clock}; corrected within {time.monotonic() - corrected_at:.2f}s")
    clock = reopened.locator("#mission-clock").inner_text()
    hours, minutes, seconds = map(int, clock.split(":"))
    assert abs(hours * 3600 + minutes * 60 + seconds - state(reopened)["event"]["remaining_seconds"]) <= 2
    screenshot(reopened, "reopened-at-r3-with-preserved-score")
    assert not errors + fresh_errors


def test_refresh_on_verification_screen_cannot_skip_next_checkpoint(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-02")
    b.scan_token(page, live["tokens"]["TH-02-R1"])
    before = state(page)
    page.reload()  # close/reopen after success, before NEXT RIDDLE is pressed
    page.wait_for_function("P27T.state().lastSyncMs > 0")
    assert snapshot(state(page)) == snapshot(before)
    # Navigate normally from whichever restored screen is visible.
    if page.locator("#screen-5:not(.hidden)").is_visible():
        page.click("#verify-proceed-btn")
    elif page.locator("#screen-2:not(.hidden)").is_visible():
        page.get_by_text("PROCEED", exact=False).first.click()
    page.wait_for_selector("#screen-3:not(.hidden)")
    assert page.evaluate("gameState.currentRiddleIndex") == 1
    assert state(page)["current_seq"] == 2
    screenshot(page, "refresh-after-r1-verification")


def test_finished_team_relogin_keeps_results_and_completion_timestamp(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-03")
    for seq in range(1, 6):
        advance(page, live, "TH-03", seq)
    before = state(page)
    assert before["finished"] and before["score"] == 100
    ctx.close()
    fresh, _ = ctx_factory()
    reopened = fresh.new_page()
    # Completed teams land directly on results, so do not use the R1 login helper.
    reopened.goto(b.BASE + "/team")
    reopened.fill("#input-team-id", "TH-03")
    reopened.fill("#input-team-pin", b.TEAM_PIN)
    reopened.click("#login-btn-label >> xpath=ancestor::button")
    reopened.wait_for_selector("#screen-6:not(.hidden)")
    assert snapshot(state(reopened)) == snapshot(before)
    expect(reopened.locator("#final-score-value")).to_have_text("100")
    expect(reopened.locator("#final-completion-code")).to_have_text(
        reopened.evaluate("gameState.completionCode"))
    screenshot(reopened, "finished-team-relogin")


def test_lost_scan_response_close_and_login_recovers_single_award(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-04")

    def lose_response(route):
        assert route.fetch().status == 200  # database committed, phone gets no response
        route.abort()

    page.route("**/api/v1/team/checkpoints/verify", lose_response)
    page.get_by_text("PROCEED", exact=False).first.click()
    page.get_by_text("SCAN CHECKPOINT", exact=False).first.click()
    page.wait_for_selector("#manual-qr-fallback:not(.hidden)")
    page.fill("#manual-qr-input", live["tokens"]["TH-04-R1"])
    page.locator("#manual-qr-fallback").get_by_text("VERIFY", exact=True).click()
    expect(page.locator("#scanner-feedback-text")).to_contain_text("SCAN STATUS UNKNOWN")
    ctx.close()
    fresh, _ = ctx_factory()
    reopened = fresh.new_page()
    b.team_login(reopened, "TH-04")
    recovered = state(reopened)
    assert recovered["current_seq"] == 2 and recovered["score"] == 20
    token = reopened.evaluate("P27T.api.token")
    status, score = b._api("GET", "/api/v1/team/score", token=token)
    assert status == 200
    assert len([row for row in score["ledger"] if row["kind"] == "earn"]) == 1


def test_expired_session_requires_login_without_losing_progress(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-06")
    advance(page, live, "TH-06", 1)
    before = state(page)
    # Expire only this team's sessions inside the fixture's disposable database.
    with sqlite3.connect(b.DB) as db:
        db.execute("UPDATE team_sessions SET expires_at = ? WHERE team_id = ?",
                   ("2000-01-01 00:00:00.000000", "TH-06"))
    page.reload()
    page.wait_for_selector("#screen-1:not(.hidden)")
    assert page.evaluate("gameState.authenticated") is False
    b.team_login(page, "TH-06")
    assert snapshot(state(page)) == snapshot(before)
    expect(page.locator("#dash-total-score")).to_contain_text("20")


def test_event_ended_while_team_closed_relogin_cannot_continue(ctx_factory, live):
    ctx, _ = ctx_factory()
    page = ctx.new_page()
    b.team_login(page, "TH-05")
    advance(page, live, "TH-05", 1)
    before = state(page)
    ctx.close()
    status, _ = b._api("POST", "/api/v1/organizer/event/end", {"reason": "recovery rehearsal"}, live["org_token"])
    assert status == 200
    try:
        fresh, _ = ctx_factory()
        reopened = fresh.new_page()
        b.team_login(reopened, "TH-05")
        after = state(reopened)
        assert snapshot(after) == snapshot(before)
        assert after["event"]["remaining_seconds"] == 0
        reopened.wait_for_function("gameState.timeExpired === true")
        token = reopened.evaluate("P27T.api.token")
        status, _ = b._api("POST", "/api/v1/team/checkpoints/verify", {"token": live["tokens"]["TH-05-R2"]}, token)
        assert status == 422
        assert state(reopened)["score"] == before["score"]
        screenshot(reopened, "event-ended-during-absence")
    finally:
        status, _ = b._api("POST", "/api/v1/organizer/event/restart", {"reason": "restore rehearsal clock", "confirm": True}, live["org_token"])
        assert status == 200
