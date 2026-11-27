#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="$(command -v python3 || command -v python)"
SETTINGS="$REPO_DIR/bridge_settings.json"
ROBOT_IP="${1:-192.168.1.104}"

echo "=== Hanwha HCR-14 MCP Bridge — Linux/macOS Auto Setup ==="
echo "Python: $PYTHON_BIN"
echo "Repo:   $REPO_DIR"

if [ ! -f "$SETTINGS" ]; then
  cp "$REPO_DIR/bridge_settings.example.json" "$SETTINGS"
fi

"$PYTHON_BIN" - "$SETTINGS" "$ROBOT_IP" "$REPO_DIR" <<'PY'
import json, secrets, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
robot_ip = sys.argv[2]
repo_dir = Path(sys.argv[3])
data = json.loads(cfg_path.read_text(encoding="utf-8"))
data["modbus_host"] = robot_ip
data["audit_log_path"] = str((repo_dir / "logs" / "bridge_audit.jsonl").resolve())
tok = str(data.get("auth_token", ""))
if not tok or tok.startswith("REPLACE-") or tok.startswith("DEFINA-"):
    data["auth_token"] = f"hcr14-local-{secrets.token_hex(16)}"
    print("[OK] Generated local auth_token in bridge_settings.json (kept hidden).")
cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

echo ""
echo "Running offline E2E test suite (7 tests)..."
"$PYTHON_BIN" "$REPO_DIR/tests/test_bridge_and_mcp.py"

echo ""
echo "Next steps:"
echo "  1. Allow inbound TCP port 502 from your robot subnet (e.g. sudo ufw allow from 192.168.1.0/24 to any port 502 proto tcp)."
echo "  2. On Linux, binding port 502 needs root or capability:"
echo "     sudo setcap 'cap_net_bind_service=+ep' \"\$(readlink -f \"$PYTHON_BIN\")\""
echo "  3. Set your PC IP in Teach Pendant -> Device Setting -> MODBUS TCP -> Edit Device (Slave ID = 1)."
echo "  4. Start the bridge:"
echo "     $PYTHON_BIN \"$REPO_DIR/bridge_server.py\" --config \"$SETTINGS\""
