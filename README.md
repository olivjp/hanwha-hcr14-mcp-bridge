# Hanwha HCR-14 — MCP & Modbus TCP Hybrid Bridge

> **Agent-First Repository:** Paste this repository URL into your AI coding assistant (**Antigravity, Claude Code, Cursor, Codex, etc.**) and ask it to *"set up the Hanwha HCR-14 bridge on my computer"*. It will follow [`AGENTS.md`](./AGENTS.md) to configure everything automatically.

Zero-dependency (Python 3.10+ stdlib core) bidirectional **Modbus TCP Hybrid Bridge**, **HCR-14 Motion Studio (3D CAM & Offline Simulator)**, **HTTP REST API**, **Safety Validator**, **Telemetry Scanner**, and **MCP Server (JSON-RPC 2.0)** validated live on a **Hanwha® HCR-14** collaborative robot running **`Rodi S/W v3.003.000.002` / `CLINK.v3.003.000.002`**.

---

## HCR-14 Motion Studio (3D CAM & Offline Simulator)

Test and inspect the 3D sealing studio completely offline (no physical robot required) using the built-in `--sim` simulator (`MockModbusHCR14`):

```bash
git clone https://github.com/olivjp/hanwha-hcr14-mcp-bridge.git
cd hanwha-hcr14-mcp-bridge
pip install -r requirements-studio.txt
python bridge_server.py --sim
# Open http://127.0.0.1:8080/
```

**Work modes (top bar):** each mode only shows the tools it needs, and switching modes closes the loaded scene after a confirmation.

| Mode | Input | Mode-specific tools | Settings tab |
|---|---|---|---|
| **Manual** | Shapes, ready-made beads, freehand drawing | Draw, 5 mm snap, command line (`Circulo(0,0,45)`), full palette | — |
| **CAD** | `.obj` / `.stl` assembly | Placement on table (X/Y/Z/Rz), seam filters (gap, min. length, hidden seams), part chips | — |
| **Câmera** | Bench photo with ArUco `ID 0` (50 mm) | ArUco badge + plane sync, image calibration (marker size, contrast, min. length, origin/anchor) | **Câmera** (mount, dictionary, marker ID) |
| **Perfilômetro** | XYZ point cloud (`.csv`/`.xyz`/`.txt`/`.npy`) in the ArUco frame | 3D groove detection (min. depth, min. length, points per seam) | **Perfilômetro** (mount, marker size, anchor) |

`POST /scene/redetect` re-runs detection on the active scene with new parameters for every mode (CAD filters, vision options, or profilometer `min_depth_mm`/`min_length_mm`/`num_points`) without re-uploading the file.

**Studio capabilities:**
- **CAD Multi-Part CAM (`cad_seams.py` + `samples/`):** Built-in multi-part assembly demos plus `.obj`/`.stl` upload (sample housing assembly included in `samples/`), automatic 3D interface/seam detection, edge selection, external/internal disambiguation, direction flip (`⇄`), and order optimization.
- **Vision Pipeline (`vision_seams.py`):** ArUco (`DICT_4X4_50`) bench calibration + multi-seam computer-vision contour extraction and C² B-spline fitting on the same `CandidateSeam` workflow.
- **3D WebGL & Kinematic Simulation (`web/mesh_gl.js`, `web/kinematics.js`):** Depth-buffered WebGL solid rendering, articulated HCR-14 IK simulation, Makita DCG180 digital-output (`DO`) toggle, travel/envelope visualization, and full safety envelope (`safety.py`) preview before arming hardware.

---

## Why Hybrid Bidirectional Modbus TCP (Port 502)?

Field testing on **Rodi `v3.003.000.002`** revealed two critical controller constraints:
1. The built-in ES5 `script` editor does **not** expose native TCP Socket functions (`SocketOpen` / `SocketRead`).
2. The Teach Pendant `MODBUS TCP` client **cannot connect to itself** (loopback `127.0.0.1` or its own LAN IP remains `Disconnected`).

This bridge solves both by splitting **Port `502/TCP`** cleanly into two directions:

```mermaid
flowchart LR
    AI["AI Agent (MCP) / Python Script / Terminal"] <-->|"MCP stdio or HTTP REST :8080 (Bearer Token)"| BR["bridge_server.py (Your PC)"]
    BR -->|"Read Pose, Joints, Temps (Robot IP :502 FC 0x03)"| HCR["HCR-14 Native Modbus Server"]
    RODI["HCR-14 MODBUS TCP Client (10 Hz loop)"] <-->|"Poll MB_CMD 128..143 (FC 0x04) / Write MB_ACK 144 & MB_STATUS 145 (FC 0x06)"| BR
    RODI -->|"setGeneralDigitalOutput(pin, state)"| TOOL["End-Effector / Digital Output (DO 0)"]
```

- **Telemetry (PC → Robot `192.168.1.104:502`):** `ModbusTCPClient` uses a **persistent TCP connection with `TCP_NODELAY`** and **single-RTT bulk reads** (`300..405`, 106 regs in 1 frame, automatic fallback to 3 persistent reads if unsupported), eliminating TCP handshake overhead and `TIME_WAIT` socket buildup.
- **Commands & Handshake (Robot → PC `<YOUR_PC_IP>:502`):** `LocalModbusCommandServer` runs inside `bridge_server.py` on `0.0.0.0:502` with **event-driven `threading.Condition` ACK wakeup (< 0.2 ms)**, `TCP_NODELAY`, `SO_KEEPALIVE`, and **post-restart `seq` anti-collision** (never collides with stale `MB_ACK`).
- **Safety & Concurrency:** Every motion passes through `safety.py`, estimates duration in `dry_run=true` (warning before the 60 s HTTP limit), enforces single-motion mutual exclusion (`HTTP 409 Conflict` against concurrent callers while letting `/stop` preempt), auto-resets `REGS[128..143]` on timeout, and turns off the tool DO on error.

---

## Quickstart for AI Agents (Automatic Setup)

Give your AI assistant this link and say:
> *"Clone this repo and follow `AGENTS.md` to set up the Hanwha HCR-14 bridge and MCP server on my machine."*

Or run manually in 2 steps:

### Windows (PowerShell)
```powershell
# 1. Generate local token, create bridge_settings.json, run offline E2E tests, and show MCP config
.\setup_auto.ps1

# 2. (Run ONCE as Administrator when connected to the robot network) Open Firewall port 502/TCP
.\setup_auto.ps1 -ConfigureFirewall

# 3. Start the bridge server (HTTP :8080 + Local Modbus Server :502)
.\setup_auto.ps1 -StartBridge
```

### Linux / macOS
```bash
chmod +x setup_auto.sh
./setup_auto.sh
python3 bridge_server.py --config bridge_settings.json
```
*(On Linux, binding privileged port `502` requires `sudo` or `sudo setcap 'cap_net_bind_service=+ep' $(readlink -f $(which python3))`.)*

---

## Teach Pendant Setup (Once per PC IP)

Full guide in [`rodi/GUIA_TEACH_PENDANT.md`](./rodi/GUIA_TEACH_PENDANT.md). Summary:
1. Connect your PC to the robot network (default lab subnet `192.168.1.0/24`, robot at `192.168.1.104`).
2. On the Teach Pendant: **`Device Setting` → `MODBUS TCP` → `Edit Device`**:
   - **IP Address:** `<YOUR_PC_IP>` (port `502` is fixed automatically)
   - **Slave ID:** `1`
3. Ensure the 3 Modbus I/O signals exist (`10 Hz`):
   - `MB_CMD`: `Register Input`, Address `128`, Quantity `16`
   - `MB_ACK`: `Register Output`, Address `144`, Quantity `1`
   - `MB_STATUS`: `Register Output`, Address `145`, Quantity `1`
   - *(optional, protocol v2)* `MB_BATCH`: `Register Input`, Address `150`, Quantity `97`
4. **CRITICAL (Rodi v3.003):** If you created or modified any `MODBUS I/O` signal, **reboot the controller/Rodi** (prevents `[CODE 45100] ReferenceError`).
5. In **`Programming`**, create a `loop` (`Always apply`) containing:
   - A `{/}` (`script`) block with [`rodi/hcr14_modbus_bridge.js`](./rodi/hcr14_modbus_bridge.js)
   - A visual **`wait` (`0.05 s`)** block right below `{/}` inside the loop *(mandatory — prevents `[CODE 45201]`)*.
6. Set Teach Pendant **`Speed`** slider to **`10%`** and press **Play**.

---

## Performance: Handshake Latency & Batch Protocol (v2)

Telemetry reads are cheap (1 RTT, sub-millisecond on LAN). The real bottleneck is the **per-command handshake**: each `MOVE_L` waits for a full Rodi signal cycle in each direction (~100 ms at `10 Hz` + `wait 0.05 s`), and the robot **stops at every waypoint**.

| `bench/bench_handshake.py --points 100` (protocol overhead only) | v1 (1 pose/handshake) | v2 `MOVE_L_BATCH` (16 poses/handshake) |
| :--- | :---: | :---: |
| `10 Hz` + `wait 0.05 s` | `10.0 s` | `0.8 s` |
| `50 Hz` + `wait 0.01 s` | `2.0 s` | `0.14 s` |

- Enable with `"modbus_batch_max_poses": 16` **plus** the `MB_BATCH` signal on the Teach Pendant (see [`rodi/GUIA_TEACH_PENDANT.md`](./rodi/GUIA_TEACH_PENDANT.md#5-protocolo-v2--lote-de-poses-move_l_batch-opcional)). Default `0` keeps protocol v1.
- `dry_run` returns `estimated_handshakes`, `execution_units` and trapezoidal-profile duration estimates at `speed_override_pct` (set it to the Teach Pendant `Speed` slider). Each batch is capped at `max_command_duration_s` (default `40 s`) so it never outlives the 60 s HTTP timeout.
- Errors travel atomically in the ACK (`MB_ACK = -seq`), so a stale `MB_STATUS` can no longer turn an `ERR` into `OK` (or vice versa).

---

## MCP Tools Exposed (`hanwha-hcr14`)

| Tool | Description |
| :--- | :--- |
| `hcr14_get_status` | Live connection, `robot_polling_active`, pose, joints, temps, safety limits |
| `hcr14_get_pose` | Live Cartesian TCP pose (`X..Rz`), joint angles (`J1..J6`), temperatures |
| `hcr14_arm_control` | Arm (`operator_confirmed=true`) or disarm physical motion |
| `hcr14_move_linear` | Linear TCP motion `MOVE_L` (defaults to `dry_run=true`) |
| `hcr14_move_arc` | Circular arc `MOVE_ARC` (requires full `hcr14_modbus_bridge.js`) |
| `hcr14_move_joint` | Joint-space motion `MOVE_J` (6 joint angles in degrees) |
| `hcr14_set_makita_gun` | Toggle allowed Digital Output (`DO`, default pin `0`) + optional wait |
| `hcr14_run_sealing_trajectory` | Execute sequential steps with automatic DO failsafe on error |
| `hcr14_set_tcp` | Blocked in Modbus mode (configure TCP on Teach Pendant) |
| `hcr14_emergency_stop` | Send `STOP` (`cmd=99`), turn off DO 0, disarm immediately |
| `hcr14_read_registers` | Read-only Modbus register inspector for diagnostics & telemetry discovery |

---

## Telemetry: Angles, Temperatures, Currents & Torques

- **Validated live:** `300..305` = Joint angles `J1..J6` (`0.1°`), `330..335` = Joint temps (`°C`), `400..405` = TCP Pose (`0.1 mm` / `0.1°`).
- **Discovering Motor Currents, Torques & Velocities:** Run the read-only scanner on the live robot:
  ```bash
  python scan_telemetry.py --host 192.168.1.104 --diff 5
  ```
  See [`docs/TELEMETRIA_CORRENTES_TORQUES.md`](./docs/TELEMETRIA_CORRENTES_TORQUES.md) for the complete candidate register table and experimental mapping protocol.

---

## Repository Structure

```text
├── README.md                              # Overview and quickstart
├── AGENTS.md                              # Autonomous setup & safety protocol for AI agents
├── requirements-studio.txt                # Optional CAM deps (numpy, scipy, opencv-python, scikit-image)
├── bridge_server.py                       # HTTP REST (:8080) + Motion Studio API + Modbus orchestration + audit log
├── modbus_transport.py                    # ModbusTCPClient + LocalModbusCommandServer (:502) + ModbusRobotHub
├── geometry.py                            # 2D/3D sealing trajectory compiler (base, local_2d, plane_6d, seam_3d)
├── cad_seams.py                           # OBJ/STL multi-part parsers, CAD demos & 3D seam/interface detector
├── vision_seams.py                        # ArUco calibration & multi-seam B-spline extraction
├── safety.py                              # Physical & kinematic safety envelope validator
├── protocol.py                            # Pose6D & ASCII frames (Socket fallback & dry-run preview)
├── mcp_server.py                          # Stdio JSON-RPC 2.0 MCP server (11 hcr14_* tools)
├── mock_hcr14_client.py                   # Offline Modbus & Socket simulators (Rodi signal-cycle model)
├── bench/bench_handshake.py               # Offline handshake latency benchmark (v1 vs v2 batch)
├── scan_telemetry.py                      # Read-only Modbus scanner for angles/velocities/currents/torques
├── bridge_settings.example.json           # Template configuration (copy to bridge_settings.json)
├── mcp_snippet.example.json               # Generic MCP client registration snippet
├── setup_auto.ps1                         # Automatic Windows setup + Firewall + connectivity test
├── setup_auto.sh                          # Automatic Linux/macOS setup + offline test runner
├── web/                                   # HCR-14 Motion Studio frontend (WebGL + Canvas 2D + IK sim)
├── samples/                               # Sample multi-part OBJ/STL CAD assemblies
├── recipes/                               # Sample sealing recipes (JSON)
├── rodi/
│   ├── hcr14_modbus_bridge.js             # Validated ES5 script for Rodi v3.003.000.002
│   └── GUIA_TEACH_PENDANT.md              # Step-by-step Teach Pendant setup & troubleshooting
├── docs/
│   └── TELEMETRIA_CORRENTES_TORQUES.md    # Guide to discovering joint current/torque Modbus registers
└── tests/
    ├── test_bridge_and_mcp.py             # Modbus & MCP E2E tests
    ├── test_cad_seams.py                  # CAD/Vision CAM seam detection tests
    ├── test_geometry_studio.py            # Studio geometry, Auth/CSRF & simulation tests
    └── test_kinematics_js.py              # Articulated HCR-14 DH/IK kinematic parity tests
```
