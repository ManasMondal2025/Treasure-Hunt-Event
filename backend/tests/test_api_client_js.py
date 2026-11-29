"""Node tests for apps/api-client.js pure helpers (base/key/error normalize)."""
import subprocess
from pathlib import Path
from shutil import which

import pytest

NODE = which("node")
CLIENT = str(Path(__file__).resolve().parents[2] / "apps" / "api-client.js")

SCRIPT = """
const api = require(%r);
const assert = require('assert');
// base: no DOM in node -> same-origin ''
assert.strictEqual(api.apiBase(), '');
// keys unique + hex
const keys = new Set(Array.from({length: 200}, api.newKey));
assert.strictEqual(keys.size, 200);
assert.ok([...keys].every(k => /^[0-9a-f]{32}$/.test(k)));
// error envelopes
assert.deepStrictEqual(api.normError(401, {detail: {code: 'auth', message: 'x'}}),
  {code: 'auth', message: 'x', status: 401});
assert.deepStrictEqual(api.normError(0, null),
  {code: 'network', message: 'no response from server', status: 0});
assert.deepStrictEqual(api.normError(500, {}),
  {code: 'server', message: 'request failed (500)', status: 500});
// client session + header assembly is DOM/fetch-bound; covered by contract tests
console.log('API_CLIENT_JS_OK');
""" % CLIENT


@pytest.mark.skipif(NODE is None, reason="Node.js is required")
def test_api_client_helpers():
    r = subprocess.run([NODE, "-e", SCRIPT], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1000:]
    assert "API_CLIENT_JS_OK" in r.stdout
