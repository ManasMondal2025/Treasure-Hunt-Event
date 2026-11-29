"""Run against a real temporary server and Chromium; no event data is touched.

Run from backend: .venv/bin/python tests/simulate_checkpoint_map.py
Screenshots and a credential-free report go to tests/_artifacts/checkpoint-map/.
QR scans use the participant UI's manual-token fallback, not a physical camera.
"""
import json
import os
from pathlib import Path
import socket
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

import test_browser as browser_tests


def main():
    tmp = tempfile.TemporaryDirectory(prefix="p27-checkpoint-simulation-")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    browser_tests.DB = str(Path(tmp.name) / "simulation.db")
    browser_tests.PORT = port
    browser_tests.BASE = f"http://127.0.0.1:{port}"
    os.environ.update(ENV="dev", SEED_ORGANIZER_ID="commander",
                      SEED_ORGANIZER_PASSWORD="simulation-only-password")
    out = Path(__file__).parent / "_artifacts" / "checkpoint-map"
    out.mkdir(parents=True, exist_ok=True)
    server = browser_tests.live.__wrapped__()
    live = next(server)
    checks, errors, frames = [], [], []
    progress = {f"TH-{i:02d}": 0 for i in range(1, 9)}
    api = browser_tests._api
    try:
        with sync_playwright() as pw:
            chromium = pw.chromium.launch(headless=True)
            context = chromium.new_context(viewport={"width": 1600, "height": 1000})
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("websocket", lambda ws: ws.on("framereceived", lambda frame: frames.append(frame)))
            browser_tests.org_login(page)
            page.get_by_role("button", name="Last Checkpoint Location").click()
            expect(page.locator(".team-marker-pin")).to_have_count(0)
            expect(page.locator("#campus-map-status")).to_contain_text("0/8")
            checks.append("No invented markers before any team verifies a checkpoint")
            page.screenshot(path=str(out / "01-before-scans.png"), full_page=True)
            status, _ = api("POST", "/api/v1/organizer/event/start",
                            {"reason": "isolated checkpoint map simulation"}, live["org_token"])
            assert status == 200
            status, checkpoints = api("GET", "/api/v1/organizer/checkpoints", token=live["org_token"])
            assert status == 200
            cp_by_code = {cp["code"]: cp for cp in checkpoints["items"]}

            def assert_map():
                """Read rendered DOM and independent server state, never set MC.state."""
                expect(page.locator(".team-marker-pin")).to_have_count(sum(n > 0 for n in progress.values()))
                status, dash = api("GET", "/api/v1/organizer/dashboard", token=live["org_token"])
                assert status == 200
                rows = {row["team_id"]: row for row in dash["teams"]}
                for tid, seq in progress.items():
                    pin = page.locator("#marker-" + tid)
                    if not seq:
                        expect(pin).to_have_count(0)
                        assert rows[tid]["last_verified"] is None
                        continue
                    cp = cp_by_code[f"R{seq}"]
                    assert rows[tid]["last_verified"]["checkpoint_id"] == cp["id"]
                    expect(pin).to_have_attribute("data-location-status", "checkpoint")
                    expect(pin).to_have_attribute("aria-label", f'{tid} · Last Verified Checkpoint: R{seq} ({cp["name"]})')
                    xy = pin.evaluate("el => [parseFloat(el.style.left), parseFloat(el.style.top)]")
                    assert abs(xy[0] - cp["x_pct"]) < .001, (tid, xy, cp)
                    assert abs(xy[1] - cp["y_pct"]) < .001, (tid, xy, cp)
                    assert pin.is_visible()

            phones, tokens = {}, {}
            for tid in progress:
                ctx = chromium.new_context(viewport={"width": 390, "height": 844})
                phone = ctx.new_page()
                phone.on("pageerror", lambda error: errors.append(str(error)))
                browser_tests.team_login(phone, tid)
                phones[tid] = (ctx, phone)
                status, auth = api("POST", "/api/v1/auth/team/login", {"team_id": tid, "pin": browser_tests.TEAM_PIN})
                assert status == 200
                tokens[tid] = auth["session_token"]

            def scan(tid, seq):
                start = time.monotonic()
                phone = phones[tid][1]
                browser_tests.scan_token(phone, live["tokens"][f"{tid}-R{seq}"])
                progress[tid] = seq
                assert_map()
                phone.click("#verify-proceed-btn")
                phone.wait_for_selector(
                    "#screen-6:not(.hidden)" if seq == 5 else "#screen-3:not(.hidden)",
                    timeout=15000,
                )
                checks.append({"team": tid, "verified": f"R{seq}", "map_verified_seconds": round(time.monotonic() - start, 2)})
                print(f"PASS {tid} R{seq}: server and rendered map agree", flush=True)

            # Eight independently authenticated phones submit through the actual UI.
            for tid in progress:
                scan(tid, 1)
            checks.append("Eight team markers coexist at the shared R1 checkpoint")
            page.screenshot(path=str(out / "02-eight-teams-r1.png"), full_page=True)

            # Bad, future and another team's credentials must not move a marker.
            for description, token in [
                ("invalid", "P27-INVALID-SIMULATION-TOKEN"),
                ("out of sequence", live["tokens"]["TH-01-R3"]),
                ("another team's token", live["tokens"]["TH-02-R2"]),
            ]:
                status, _ = api("POST", "/api/v1/team/checkpoints/verify", {"token": token}, tokens["TH-01"])
                assert status == 422, (description, status)
                assert_map()
                checks.append(description + " rejected; all map markers unchanged")

            # Different teams finish different numbers of checkpoints.
            targets = [5, 4, 3, 2, 1, 3, 2, 1]
            for tid, target in zip(progress, targets):
                for seq in range(2, target + 1):
                    scan(tid, seq)
            page.screenshot(path=str(out / "03-different-last-checkpoints.png"), full_page=True)

            # An old successful token must not regress the last-checkpoint marker.
            before = api("GET", "/api/v1/organizer/dashboard", token=live["org_token"])[1]
            api("POST", "/api/v1/team/checkpoints/verify", {"token": live["tokens"]["TH-02-R1"]}, tokens["TH-02"])
            after = api("GET", "/api/v1/organizer/dashboard", token=live["org_token"])[1]
            assert before["teams"] == after["teams"]
            assert_map()
            checks.append("Replaying old R1 token does not regress TH-02 from R4 or alter scores")

            # Reload uses the database; no browser-memory patching or forced sync.
            page.reload()
            # Mission Control deliberately requires sign-in again on every boot.
            page.wait_for_selector("#mc-login-overlay:not(.hidden)")
            page.fill("#mc-org-id", "commander")
            page.fill("#mc-org-pw", browser_tests.ORG_PW)
            page.click("#mc-login-btn")
            page.wait_for_function("window.P27O && window.P27O.lastSyncMs() > 0")
            assert_map()
            checks.append("All checkpoint markers recover correctly after organiser reload and sign-in")
            page.get_by_role("button", name="Current Location").click()
            expect(page.locator(".team-marker-pin")).to_have_count(0)
            page.get_by_role("button", name="Last Checkpoint Location").click()
            assert_map()
            checks.append("Switching GPS mode and back preserves verified checkpoint positions")

            # Verify actual pixel alignment to the displayed image at two aspect ratios.
            for width, height in [(1280, 800), (1920, 1080)]:
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_function("""() => {
                  const v = document.querySelector('#campus-map-wrapper');
                  const i = document.querySelector('#campus-map-image');
                  const l = document.querySelector('#team-pins-container');
                  const scale = Math.min(v.clientWidth/i.naturalWidth, v.clientHeight/i.naturalHeight);
                  return Math.abs(l.clientWidth - i.naturalWidth*scale) < 2 &&
                         Math.abs(l.clientHeight - i.naturalHeight*scale) < 2;
                }""")
                assert_map()
                for tid, seq in progress.items():
                    cp = cp_by_code[f"R{seq}"]
                    box = page.locator("#team-pins-container").bounding_box()
                    pin = page.locator("#marker-" + tid).bounding_box()
                    assert abs(pin["x"] + pin["width"]/2 - (box["x"] + box["width"]*cp["x_pct"]/100)) < 2
                    assert abs(pin["y"] + pin["height"]/2 - (box["y"] + box["height"]*cp["y_pct"]/100)) < 2
                checks.append(f"Checkpoint markers remain image-aligned at {width}x{height}")
            page.screenshot(path=str(out / "04-after-reload-and-resize.png"), full_page=True)

            # Finish all remaining teams to cover every team's R1 through R5.
            for tid in progress:
                for seq in range(progress[tid] + 1, 6):
                    scan(tid, seq)
            page.screenshot(path=str(out / "05-all-teams-finished.png"), full_page=True)
            parsed = []
            for frame in frames:
                try:
                    parsed.append(json.loads(frame))
                except (ValueError, TypeError):
                    pass
            verified_events = [m for m in parsed if m.get("type") == "event" and "verified" in m.get("kind", "")]
            assert verified_events, "No verification event reached the organiser WebSocket"
            assert not errors, errors
            report = {"result": "PASS", "successful_ui_scans": 40,
                      "final_checkpoints": progress, "checks": checks,
                      "organizer_verification_websocket_events": len(verified_events),
                      "javascript_errors": errors,
                      "limitations": ["Manual-token UI simulates QR payloads; no physical camera", "SQLite disposable database", "Checks map coordinates against configured checkpoints, not surveyed campus positions", "Teams sharing a checkpoint have overlapping markers"]}
            (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
            print(f"PASS: 40 UI scans, all eight teams, reload and resize. Evidence: {out}", flush=True)
            chromium.close()
    finally:
        server.close()
        tmp.cleanup()


if __name__ == "__main__":
    main()
