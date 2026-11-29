"""Camera pixel decoding and delayed permission / geolocation failure scenarios."""
import json

import pytest
from playwright.sync_api import expect

import test_browser as b

pytestmark = b.pytestmark
live = b.live
ctx_factory = b.ctx_factory


def scan_screen(page):
    page.get_by_text("PROCEED", exact=False).first.click()
    page.get_by_text("SCAN CHECKPOINT", exact=False).first.click()
    page.wait_for_selector("#screen-4:not(.hidden)")


def test_real_qr_pixels_decoded_and_verified_without_manual_entry(ctx_factory, live):
    qrcode = pytest.importorskip("qrcode", reason="optional camera simulation dependency")
    qr = qrcode.QRCode(border=4)
    qr.add_data(live["tokens"]["TH-01-R1"])
    qr.make(fit=True)
    ctx, _ = ctx_factory()
    ctx.add_init_script("""(() => {
        delete window.BarcodeDetector;
        const matrix = MATRIX;
        navigator.mediaDevices.getUserMedia = async () => {
            const c = document.createElement('canvas'); c.width=c.height=480;
            const ctx=c.getContext('2d');
            const draw=()=>{ctx.fillStyle='white';ctx.fillRect(0,0,480,480);
                const step=Math.floor(440/matrix.length), origin=Math.floor((480-step*matrix.length)/2);
                ctx.fillStyle='black'; matrix.forEach((row,y)=>row.forEach((black,x)=>{if(black)ctx.fillRect(origin+x*step,origin+y*step,step,step);}));};
            draw(); const stream=c.captureStream(10);
            const timer=setInterval(draw,100);
            stream.getTracks()[0].addEventListener('ended',()=>clearInterval(timer));
            window.testCameraStream=stream; return stream;
        };
    })();""".replace("MATRIX", json.dumps(qr.get_matrix())))
    page = ctx.new_page()
    b.team_login(page, "TH-01")
    with page.expect_response("**/api/v1/team/checkpoints/verify") as verified:
        scan_screen(page)
    assert verified.value.status == 200
    page.wait_for_selector("#screen-5:not(.hidden)")
    expect(page.locator("#verified-screen-score")).to_have_text("20")
    assert page.locator("#manual-qr-input").input_value() == ""
    assert page.evaluate("testCameraStream.getTracks().every(track=>track.readyState==='ended')")


def test_delayed_camera_permission_after_leaving_scanner_stops_tracks(ctx_factory, live):
    ctx, _ = ctx_factory()
    ctx.add_init_script("""navigator.mediaDevices.getUserMedia = () => new Promise(resolve => {
        window.releaseTestCamera = () => {
            const canvas=document.createElement('canvas');canvas.width=canvas.height=100;
            window.testCameraStream=canvas.captureStream(1);resolve(window.testCameraStream);
        };
    });""")
    page = ctx.new_page()
    b.team_login(page, "TH-02")
    scan_screen(page)
    page.wait_for_function("typeof releaseTestCamera === 'function'")
    page.get_by_title("Back to Riddle", exact=True).click()
    page.wait_for_selector("#screen-3:not(.hidden)")
    page.evaluate("releaseTestCamera()")
    page.wait_for_function("testCameraStream.getTracks().every(track=>track.readyState==='ended')", timeout=3000)
    assert page.evaluate("cameraStream === null")


def test_geolocation_permission_denial_does_not_block_checkpoints(ctx_factory, live):
    ctx, _ = ctx_factory()
    ctx.add_init_script("""navigator.geolocation.getCurrentPosition = (ok, fail) => fail({code:1});""")
    page = ctx.new_page()
    b.team_login(page, "TH-03")
    page.get_by_role("button", name="Share location").click()
    expect(page.locator("#team-location-status")).to_contain_text("permission denied")
    b.scan_token(page, live["tokens"]["TH-03-R1"])
    expect(page.locator("#verified-screen-score")).to_have_text("20")


def test_background_scanner_releases_camera_and_reopens_on_return(ctx_factory, live):
    from test_browser_edge_cases import visibility
    ctx, _ = ctx_factory()
    ctx.add_init_script("""window.testStreams=[];
        navigator.mediaDevices.getUserMedia=async()=>{
            const c=document.createElement('canvas');c.width=c.height=100;
            const stream=c.captureStream(1);testStreams.push(stream);return stream;
        };""")
    page = ctx.new_page()
    b.team_login(page, "TH-04")
    scan_screen(page)
    page.wait_for_function("testStreams.length === 1 && cameraStream !== null")
    visibility(page, "hidden")
    page.wait_for_function("testStreams[0].getTracks().every(track=>track.readyState==='ended')", timeout=3000)
    visibility(page, "visible")
    page.wait_for_function("testStreams.length === 2 && cameraStream !== null", timeout=4000)
    assert page.evaluate("gameState.activeScreen") == 4
