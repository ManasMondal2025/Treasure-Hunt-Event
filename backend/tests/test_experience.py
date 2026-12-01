"""Live browser checks for presentation controls and organiser event wall."""
from pathlib import Path
import re

from playwright.sync_api import expect

import test_browser as b

pytestmark = b.pytestmark
live = b.live
ctx_factory = b.ctx_factory


def test_team_journey_unlock_and_optional_feedback(ctx_factory, live):
    context, errors = ctx_factory(viewport={"width": 390, "height": 844})
    page = context.new_page()
    b.team_login(page, "TH-06")
    expect(page.locator("#dashboard-journey li[data-state='current']")).to_have_count(1)
    assert page.locator("#dashboard-journey li[data-state='solved']").count() == 0
    toggle = page.locator("#mission-effects-toggle")
    expect(toggle).to_have_attribute("aria-pressed", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "true")
    b.scan_token(page, live["tokens"]["TH-06-R1"])
    page.locator("#verify-proceed-btn").click()
    page.wait_for_selector("#screen-3:not(.hidden)")
    expect(page.locator("#riddle-artwork")).to_have_class(re.compile(r"\bp27-unlocking\b"), timeout=3000)
    expect(page.locator("#riddle-journey li[data-state='solved']")).to_have_count(1)
    expect(page.locator("#riddle-journey li[data-state='current']")).to_have_count(1)
    expect(page.locator("#sector-hud-tag")).to_have_text("Riddle 02 / 05")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not [error for error in errors if error.startswith("pageerror:")], errors
    output = Path(__file__).parent / "_artifacts" / "experience"
    output.mkdir(parents=True, exist_ok=True)
    expect(page.locator("#riddle-artwork")).not_to_have_class(re.compile(r"\bp27-unlocking\b"))
    page.screenshot(path=str(output / "team-journey-mobile.png"), full_page=True)


def test_event_wall_and_accuracy_ring(ctx_factory, live):
    context, errors = ctx_factory(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    b.org_login(page)
    page.locator("#nav-wall").click()
    expect(page.locator("#view-wall")).to_be_visible()
    expect(page.locator("#nav-wall")).to_have_class(re.compile(r"\bglow-cyan\b"))
    expect(page.locator("#nav-overview")).not_to_have_class(re.compile(r"\bglow-cyan\b"))
    assert not [error for error in errors if error.startswith("pageerror:")], errors
    expect(page.locator(".p27-wall-card")).to_have_count(8)
    expect(page.locator(".p27-wall-meta")).to_contain_text("8 teams")
    status, auth = b._api("POST", "/api/v1/auth/team/login", {"team_id": "TH-07", "pin": b.TEAM_PIN})
    assert status == 200
    status, _ = b._api("POST", "/api/v1/team/checkpoints/verify", {"token": live["tokens"]["TH-07-R1"]}, auth["session_token"])
    assert status == 200
    b._api("POST", "/api/v1/team/location", {
        "lat": 22.63025, "lng": 88.35335, "accuracy_m": 12,
        "reported_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }, auth["session_token"])
    page.evaluate("P27O.sync()")
    expect(page.locator(".p27-wall-feed")).to_contain_text("TH-07 verified R1")
    page.locator("#nav-overview").click()
    page.locator("#map-mode-current").click()
    expect(page.locator("#marker-TH-07 [data-accuracy-ring]")).to_have_count(1)
    expect(page.locator("#marker-TH-07")).to_have_attribute("aria-label", __import__("re").compile("accuracy ±12 m"))
    output = Path(__file__).parent / "_artifacts" / "experience"
    output.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(output / "organizer-accuracy-ring.png"), full_page=True)
    page.locator("#map-mode-checkpoint").click()
    expect(page.locator("#marker-TH-07 [data-accuracy-ring]")).to_have_count(0)
    assert not [error for error in errors if error.startswith("pageerror:")], errors
    page.locator("#nav-wall").click()
    page.screenshot(path=str(output / "organizer-event-wall.png"), full_page=True)
