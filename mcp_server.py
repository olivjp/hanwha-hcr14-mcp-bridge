"""Servidor MCP stdio (JSON-RPC 2.0) para controle seguro do Hanwha HCR-14."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List

BRIDGE_URL = os.environ.get("HCR14_BRIDGE_URL", "http://127.0.0.1:8080").rstrip("/")
AUTH_TOKEN = os.environ.get("HCR14_AUTH_TOKEN", "")
HTTP_TIMEOUT = float(os.environ.get("HCR14_HTTP_TIMEOUT", "60.0"))

SERVER_INFO = {"name": "hanwha-hcr14", "version": "1.1.0"}

POSE_SCHEMA = {
    "type": "object",
    "properties": {
        "x": {"type": "number"},
        "y": {"type": "number"},
        "z": {"type": "number"},
        "rx": {"type": "number"},
        "ry": {"type": "number"},
        "rz": {"type": "number"},
    },
    "required": ["x", "y", "z", "rx", "ry", "rz"],
}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "hcr14_get_status",
        "description": "Retorna estado armado, conexão Modbus, polling do Rodi, pose/juntas/temperaturas ao vivo e limites de segurança.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "hcr14_get_pose",
        "description": "Lê pose cartesiana (X,Y,Z,Rx,Ry,Rz), ângulos das juntas J1..J6 e temperaturas ao vivo.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "hcr14_arm_control",
        "description": "Arma ou desarma o envio de movimentos físicos. Armar exige operator_confirmed=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "armed": {"type": "boolean"},
                "operator_confirmed": {"type": "boolean", "default": False},
            },
            "required": ["armed"],
        },
    },
    {
        "name": "hcr14_move_linear",
        "description": "Executa ou valida (dry_run=true) movimento linear cartesiano MOVE_L no HCR-14.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pose": POSE_SCHEMA,
                "vel_mm_s": {"type": "number"},
                "acc_mm_s2": {"type": "number", "default": 500.0},
                "blend_mm": {"type": "number", "default": 0.0},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["pose", "vel_mm_s"],
        },
    },
    {
        "name": "hcr14_move_arc",
        "description": "Executa ou valida movimento em arco circular MOVE_ARC (requer script Opção A no Rodi).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "via_pose": POSE_SCHEMA,
                "end_pose": POSE_SCHEMA,
                "vel_mm_s": {"type": "number"},
                "acc_mm_s2": {"type": "number", "default": 500.0},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["via_pose", "end_pose", "vel_mm_s"],
        },
    },
    {
        "name": "hcr14_move_joint",
        "description": "Executa ou valida movimento no espaço das juntas MOVE_J (6 ângulos em graus).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "joints": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 6,
                    "maxItems": 6,
                },
                "vel_pct": {"type": "number", "default": 20.0},
                "acc_pct": {"type": "number", "default": 20.0},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["joints"],
        },
    },
    {
        "name": "hcr14_set_makita_gun",
        "description": "Aciona ou desliga a saída digital (DO) da pistola Makita DCG180, com espera opcional.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "state": {"type": "boolean"},
                "pin": {"type": "integer", "default": 0},
                "wait_seconds": {"type": "number", "default": 0.0},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["state"],
        },
    },
    {
        "name": "hcr14_run_sealing_trajectory",
        "description": "Valida ou executa lista sequencial de passos (selagem), desligando a Makita em caso de falha.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "steps": {"type": "array", "items": {"type": "object"}},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["steps"],
        },
    },
    {
        "name": "hcr14_set_tcp",
        "description": "Define TCP (bloqueado no modo Modbus v3.003; configurar diretamente no Teach Pendant).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pose": POSE_SCHEMA,
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["pose"],
        },
    },
    {
        "name": "hcr14_emergency_stop",
        "description": "Envia STOP (cmd=99), desliga a pistola Makita (DO 0) e desarma imediatamente a ponte.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "hcr14_read_registers",
        "description": "Lê registradores Modbus nativos do HCR-14 (somente leitura) para telemetria/diagnóstico de ângulos, correntes e torques.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_addr": {"type": "integer"},
                "count": {"type": "integer", "default": 6},
                "fc": {"type": "integer", "default": 3},
            },
            "required": ["start_addr"],
        },
    },
]


def _bridge_call(method: str, path: str, payload: Dict[str, Any] | None = None) -> Dict[str, Any]:
    url = f"{BRIDGE_URL}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {AUTH_TOKEN}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"ok": False, "error": body}
        parsed["http_status"] = exc.code
        return parsed
    except Exception as exc:
        return {"ok": False, "error": f"Falha de comunicação com bridge_server ({url}): {exc}"}


def dispatch_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "hcr14_get_status":
        return _bridge_call("GET", "/status")
    if name == "hcr14_get_pose":
        resp = _bridge_call("POST", "/command", {"step": {"cmd": "GET_POSE"}, "dry_run": False})
        if resp.get("ok") and resp.get("results"):
            return resp["results"][0]
        return resp
    if name == "hcr14_arm_control":
        armed = bool(args["armed"])
        if not armed:
            return _bridge_call("POST", "/disarm", {})
        return _bridge_call(
            "POST",
            "/arm",
            {"armed": True, "operator_confirmed": bool(args.get("operator_confirmed", False))},
        )
    if name == "hcr14_move_linear":
        step = {
            "cmd": "MOVE_L",
            "pose": args["pose"],
            "vel_mm_s": args["vel_mm_s"],
            "acc_mm_s2": args.get("acc_mm_s2", 500.0),
            "blend_mm": args.get("blend_mm", 0.0),
        }
        return _bridge_call("POST", "/command", {"step": step, "dry_run": bool(args.get("dry_run", True))})
    if name == "hcr14_move_arc":
        step = {
            "cmd": "MOVE_ARC",
            "via_pose": args["via_pose"],
            "end_pose": args["end_pose"],
            "vel_mm_s": args["vel_mm_s"],
            "acc_mm_s2": args.get("acc_mm_s2", 500.0),
        }
        return _bridge_call("POST", "/command", {"step": step, "dry_run": bool(args.get("dry_run", True))})
    if name == "hcr14_move_joint":
        step = {
            "cmd": "MOVE_J",
            "joints": args["joints"],
            "vel_pct": args.get("vel_pct", 20.0),
            "acc_pct": args.get("acc_pct", 20.0),
        }
        return _bridge_call("POST", "/command", {"step": step, "dry_run": bool(args.get("dry_run", True))})
    if name == "hcr14_set_makita_gun":
        steps: List[Dict[str, Any]] = [
            {"cmd": "SET_DO", "pin": int(args.get("pin", 0)), "state": bool(args["state"])}
        ]
        wait_s = float(args.get("wait_seconds", 0.0))
        if wait_s > 0:
            steps.append({"cmd": "WAIT", "seconds": wait_s})
        return _bridge_call("POST", "/trajectory", {"steps": steps, "dry_run": bool(args.get("dry_run", True))})
    if name == "hcr14_run_sealing_trajectory":
        return _bridge_call(
            "POST",
            "/trajectory",
            {"steps": args["steps"], "dry_run": bool(args.get("dry_run", True))},
        )
    if name == "hcr14_set_tcp":
        step = {"cmd": "SET_TCP", "pose": args["pose"]}
        return _bridge_call("POST", "/command", {"step": step, "dry_run": bool(args.get("dry_run", True))})
    if name == "hcr14_emergency_stop":
        return _bridge_call("POST", "/stop", {})
    if name == "hcr14_read_registers":
        return _bridge_call(
            "POST",
            "/registers/read",
            {
                "start_addr": int(args["start_addr"]),
                "count": int(args.get("count", 6)),
                "fc": int(args.get("fc", 3)),
            },
        )
    return {"ok": False, "error": f"Ferramenta MCP desconhecida: {name}"}


def handle_rpc(msg: Dict[str, Any]) -> Dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        result = dispatch_tool(tool_name, tool_args)
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                "isError": not bool(result.get("ok", False)),
            },
        }
    if msg_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Método não suportado: {method}"},
    }


def main() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
        else:
            resp = handle_rpc(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
