#!/usr/bin/env bash
# healthcheck.sh — Pre-event connectivity and sanity check.
# Usage: ./scripts/healthcheck.sh [base_url]
# Returns exit 0 if all checks pass, 1 if any fail.
set -euo pipefail

BASE="${1:-http://127.0.0.1:8000}"
FAIL=0

check() {
    local desc="$1" url="$2" expected="$3"
    HTTP=$(curl -s -o /dev/null -w "%{http_code}" "$url")
    if [[ "$HTTP" == "$expected" ]]; then
        echo "  ✓ $desc ($HTTP)"
    else
        echo "  ✗ $desc (expected $expected, got $HTTP)"
        FAIL=1
    fi
}

echo "=== Perceptron'27 Health Check: $BASE ==="
check "API health"         "$BASE/api/health"       200
check "Team frontend"      "$BASE/team"             200
check "Organizer frontend" "$BASE/organizer"        200
check "API client JS"      "$BASE/api-client.js"    200
check "Team JS"            "$BASE/p27-team.js"      200
check "Organizer JS"       "$BASE/p27-organizer.js" 200
check "Team experience JS" "$BASE/team-static/experience.js" 200
check "Event wall JS"      "$BASE/organizer-static/experience.js" 200
check "Team stylesheet"    "$BASE/team-static/hud.css" 200
check "Organizer stylesheet" "$BASE/organizer-static/hud.css" 200
check "QR decoder"         "$BASE/team-static/jsQR.js" 200
check "Campus map"         "$BASE/rkmveri-map.png" 200
check "Campus map JS"      "$BASE/organizer-static/campus-map.js" 200
check "OpenAPI schema"     "$BASE/api/openapi.json" 200

echo ""
if [[ $FAIL -eq 0 ]]; then
    echo "✓ All checks PASSED"
else
    echo "✗ One or more checks FAILED"
    exit 1
fi
