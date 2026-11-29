"""Verify every riddle banner and hidden checkpoint labels in live mobile journeys."""
from pathlib import Path

import pytest
from playwright.sync_api import expect

import test_browser as b

pytestmark = b.pytestmark
live = b.live
ctx_factory = b.ctx_factory

ART = ("compass", "key", "fractal", "signal", "vault")


@pytest.mark.parametrize("width,team", [(360, "TH-01"), (390, "TH-02")])
def test_all_five_banners_hide_locations_through_live_journey(ctx_factory, live, width, team):
    ctx, errors = ctx_factory(viewport={"width": width, "height": 844})
    page = ctx.new_page()
    b.team_login(page, team)
    page.click("#mission-continue-btn")
    output = Path(__file__).parent / "_artifacts" / "riddle-art"
    output.mkdir(parents=True, exist_ok=True)
    for seq, motif in enumerate(ART, start=1):
        page.wait_for_selector("#screen-3:not(.hidden)")
        source = f"/team-static/riddle-art/riddle-{seq:02d}-{motif}.jpg"
        expect(page.locator("#riddle-banner")).to_have_attribute("src", source)
        page.wait_for_function("""() => {
            const image = document.querySelector('#riddle-banner');
            return image.complete && image.naturalWidth === 1200;
        }""")
        expect(page.locator("#sector-hud-tag")).to_have_text(f"Riddle {seq:02d} / 05")
        assert page.locator("#riddle-artwork svg").count() == 0
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        token = page.evaluate("P27T.api.token")
        status, state = b._api("GET", "/api/v1/team/state", token=token)
        assert status == 200 and state["score"] == (seq - 1) * 20
        assert all(p["checkpoint"] is None for p in state["puzzles"][seq - 1:])
        page.evaluate("renderNetworkModal()")
        rows = page.locator("#network-node-list > div")
        for index in range(seq - 1, 5):
            expect(rows.nth(index).locator("div").first.locator("div").nth(1)).to_have_text("Location undisclosed")
        # Capture the settled card after the transition notification disappears.
        page.wait_for_selector("#hud-toast-banner", state="hidden")
        page.evaluate("document.fonts.ready")
        page.screenshot(path=str(output / f"riddle-{seq:02d}-{width}.png"), full_page=True)
        b.scan_token(page, live["tokens"][f"{team}-R{seq}"])
        expect(page.locator("#screen-5")).to_be_visible()
        status, verified = b._api("GET", "/api/v1/team/state", token=token)
        assert status == 200
        assert verified["puzzles"][seq - 1]["checkpoint"]["name"]
        page.click("#verify-proceed-btn")
    page.wait_for_selector("#screen-6:not(.hidden)")
    assert verified["finished"] and verified["score"] == 100
    assert not [error for error in errors if error.startswith("pageerror:")], errors
