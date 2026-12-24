# AGENTS.md — Autonomous Setup & Safety Protocol for AI Assistants

> If a user gave you this repository URL and asked you to connect their computer/AI to a **Hanwha HCR-14** collaborative robot (`Rodi v3.003.000.002`), follow the deterministic steps below.

---

## 1. Automated Installation Checklist (Execute in Order)

1. **Verify Python 3.10+** (`python --version` or `python3 --version`). No `pip install` is required — the entire stack uses the Python standard library only.
2. **Create local configuration (`bridge_settings.json`):**
   - Copy `bridge_settings.example.json` to `bridge_settings.json` (never commit `bridge_settings.json`, it is in `.gitignore`).
   - Generate a random local `auth_token` (e.g., 32 hex chars) and write it into `bridge_settings.json`.
   - Ask the user for their robot IP if different from the default `192.168.1.104`.
3. **Run the offline E2E test suite (must pass 16/16):**
   ```bash
   python -m unittest -v tests/test_bridge_and_mcp.py
   ```
4. **Register the MCP server (`hanwha-hcr14`) in the user's AI client:**
   - Use the absolute path to the user's `python` executable and absolute path to `mcp_server.py`.
   - Set environment variables:
     - `HCR14_BRIDGE_URL`: `"http://127.0.0.1:8080"`
     - `HCR14_AUTH_TOKEN`: `<exact same token from bridge_settings.json>`
     - `HCR14_HTTP_TIMEOUT`: `"60.0"`
     - `PYTHONUTF8`: `"1"`
   - On Windows, the user can run `.\setup_auto.ps1 -RegisterMcp` (or edit their MCP config file using `mcp_snippet.example.json`).
5. **Open Inbound Port `502/TCP` on the User's Firewall:**
   - The robot initiates outbound Modbus TCP connections to the user's PC on port `502`.
   - On Windows (PowerShell as Admin): `.\setup_auto.ps1 -ConfigureFirewall`.
   - On Linux: allow TCP `502` in `ufw`/`iptables` and grant `cap_net_bind_service` to Python (or run with `sudo`).
6. **Instruct the User on the Teach Pendant (One-Time per PC IP):**
   - Detect the user's LAN/Wi-Fi IP on the robot subnet (e.g. `192.168.1.XXX`).
   - Tell the user to set that IP in Teach Pendant **`Device Setting → MODBUS TCP → Edit Device`** (`Slave ID = 1`), verify `MB_CMD` (`128`, qty `16`), `MB_ACK` (`144`, qty `1`), `MB_STATUS` (`145`, qty `1`), (optional protocol v2: `MB_BATCH` (`150`, qty `97`) + `modbus_batch_max_poses: 16`), reboot Rodi if any I/O signal was added/changed, load `rodi/hcr14_modbus_bridge.js` inside a `loop (Always apply)` + `wait 0.05 s`, set **`Speed = 10%`**, and press **Play**.
7. **Start the Bridge & Verify Connectivity:**
   ```bash
   python bridge_server.py --config bridge_settings.json
   ```
   Call `hcr14_get_status()` and confirm **both** `connected: true` and `command_server.robot_polling_active: true`.

---

## 2. Mandatory Safety Rules for AI Agents Operating the Robot

1. **Always check status first:** Call `hcr14_get_status()` and verify `connected: true` and `command_server.robot_polling_active: true` before sending commands.
2. **Always dry-run first:** Never send a physical movement (`dry_run=false`) without first validating the exact same step/trajectory with `dry_run=true`.
3. **Explicit human confirmation required:** Only call `hcr14_arm_control(armed=true, operator_confirmed=true)` after the human operator in the robot cell explicitly confirms the workspace is clear and E-Stop is within reach.
4. **Respect safety limits:** Never loosen `safety` limits (`z_min_mm`, `max_linear_vel_mm_s`, `allowed_do_pins`) in `bridge_settings.json` without physical verification on the workbench.
5. **Respect the 60-second HTTP timeout:** Split long trajectories into batches taking less than ~45 seconds each.
6. **Always disarm when done:** Call `hcr14_arm_control(armed=false)` immediately after completing a routine or on any error.
7. **On any unexpected behavior:** Call `hcr14_emergency_stop()` immediately.

---

## 3. Execution Mode & Verification Contract (`verify`)

- **Execution mode:** **Local-only** for real robot/Modbus TCP/camera/hardware sessions (`192.168.1.104:502`). Pure software refactors/PRs can run in cloud/isolated branches as long as heavy ML weights (`models/*.pt`) stay outside Git (stored on Google Drive Data Lake).
- **Mandatory `verify` command (offline, zero hardware risk) before finishing any code edit:**
  ```bash
  python -m unittest discover -s tests -p "test_*.py" -v
  ```
- **Done criteria:** All discovered unit tests pass with exit code `0`, `bridge_settings.json` and `*.pt` remain untracked (ignored by `.gitignore`).
