import hmac
import json
import os
import queue
import socket
import sqlite3
import threading
import time
from datetime import datetime, timezone

from flask import Flask, Response, abort, jsonify, render_template, request, send_from_directory, stream_with_context

from navigation import (
    DESTINATIONS,
    FLOORS,
    START_PX,
    NavigationEngine,
    classify_relative_direction,
    get_floors_metadata,
    is_stairs_px,
)
from vision import CameraVisionManager

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024  # allow settings/trip payloads while staying small

API_KEY = os.environ.get("TELEMETRY_API_KEY", "")
DB_PATH = os.environ.get("HAPTIGUIDE_DB", os.path.join(os.path.dirname(__file__), "haptiguide.db"))

DEFAULT_SETTINGS = {
    "theme": "glass",
    "glassIntensity": 75,
    "cardOpacity": 72,
    "animations": True,
    "reducedMotion": False,
    "transitionSpeed": "normal",
    "pollInterval": 1500,
    "connectionTimeout": 5000,
    "vibrationIntensity": 80,
    "pulseDuration": 300,
    "turnPreviewDist": 5,
    "obstacleAlert": True,
    "disconnectAlert": True,
    "batteryAlert": True,
    "batteryThreshold": 20,
    "dateFormat": "short",
    "clockFormat": "12",
}

STATIC_EXT = {".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".ico", ".webp"}

_lock = threading.Lock()
engine = NavigationEngine()

# Real-time SSE subscribers
_subscribers: list = []
_sub_lock = threading.Lock()

# Device & telemetry state
latest_data = {
    "distance_cm": None,
    "left_cm": None,
    "right_cm": None,
    "battery": None,
    "obstacle": False,
    "wifi_ip": None,
    "heading_deg": None,
    "pos_x": None,
    "pos_y": None,
    "updated_at": None,
}
last_seen: datetime | None = None
_was_online = False

# Active navigation state
nav_state = {
    "active": False,
    "floor": "Floor 2",
    "destination_key": "e204",
    "destination_name": DESTINATIONS["e204"]["name"],
    "start": list(START_PX),
    "user_pos": list(START_PX),
    "user_heading": None,
    "heading_source": "preview",
    "route": None,
    "blocked_route": None,
    "alternative_route": None,
    "direction": "PREVIEW",
    "status": "idle",
    "started_at": None,
    "obstacle_count": 0,
    "reroute_count": 0,
    "has_stairs": False,
}

# Haptic command queue & acknowledgment tracking
_haptic_seq = 0
haptic_state = {
    "last_command": None,
    "pending_for_esp32": None,
    "acknowledged_id": None,
    "ack_status": "idle",  # idle | pending | acknowledged | offline
    "applied_intensity": DEFAULT_SETTINGS["vibrationIntensity"],
    "applied_duration_ms": DEFAULT_SETTINGS["pulseDuration"],
}


def _init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                data TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                start_location TEXT NOT NULL,
                destination TEXT NOT NULL,
                destination_key TEXT NOT NULL,
                distance_m REAL NOT NULL,
                duration_s INTEGER NOT NULL,
                obstacle_count INTEGER NOT NULL DEFAULT 0,
                reroute_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        conn.commit()


def _load_settings_from_db() -> dict:
    try:
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("SELECT data FROM settings WHERE id = 1").fetchone()
            if row:
                loaded = json.loads(row[0])
                if isinstance(loaded, dict):
                    return {**DEFAULT_SETTINGS, **loaded}
    except Exception:
        pass
    return dict(DEFAULT_SETTINGS)


def _save_settings_to_db(cfg: dict) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO settings (id, data) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
            (json.dumps(cfg),),
        )
        conn.commit()


_init_db()
current_settings = _load_settings_from_db()


def _online_window_s() -> float:
    return max(1.0, float(current_settings.get("connectionTimeout", 5000)) / 1000.0)


def _is_online_locked() -> bool:
    return bool(last_seen and (datetime.now(timezone.utc) - last_seen).total_seconds() <= _online_window_s())


def _emit_event(event_name: str, payload: dict) -> None:
    msg = f"event: {event_name}\ndata: {json.dumps(payload)}\n\n"
    with _sub_lock:
        dead = []
        for q in _subscribers:
            try:
                q.put_nowait(msg)
            except queue.Full:
                dead.append(q)
        for q in dead:
            _subscribers.remove(q)


def _queue_haptic_command_locked(instruction: str, motors: list[str], online: bool) -> dict:
    global _haptic_seq
    _haptic_seq += 1
    cmd = {
        "id": _haptic_seq,
        "instruction": instruction,
        "motors": motors,
        "intensity": int(current_settings.get("vibrationIntensity", 80)),
        "duration_ms": int(current_settings.get("pulseDuration", 300)),
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }
    haptic_state["last_command"] = cmd
    if online:
        haptic_state["pending_for_esp32"] = cmd
        haptic_state["ack_status"] = "pending"
        _emit_event("haptic_command_sent", {"command": cmd, "status": "pending"})
    else:
        haptic_state["pending_for_esp32"] = None
        haptic_state["ack_status"] = "offline"
    return cmd


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/healthz")
def healthz():
    return "ok", 200


@app.get("/manifest.json")
def pwa_manifest():
    return send_from_directory(app.static_folder, "manifest.json", mimetype="application/manifest+json")


@app.get("/service-worker.js")
def pwa_service_worker():
    resp = send_from_directory(app.static_folder, "service-worker.js", mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@app.get("/api/network-info")
def network_info():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        host_ip = socket.gethostbyname(socket.gethostname())
        if host_ip and not host_ip.startswith("127."):
            ips.add(host_ip)
    except Exception:
        pass
    port = int(os.environ.get("PORT", 5000))
    lan_list = sorted(ips)
    cert_dir = os.path.join(os.path.dirname(__file__), "certs")
    has_ssl = (
        os.environ.get("DISABLE_HTTPS", "") != "1"
        and os.path.exists(os.path.join(cert_dir, "server.crt"))
        and os.path.exists(os.path.join(cert_dir, "server.key"))
    )
    scheme = "https" if has_ssl else "http"
    return jsonify({
        "ok": True,
        "lan_ips": lan_list,
        "port": port,
        "https_enabled": has_ssl,
        "protocol": scheme,
        "mobile_urls": [f"{scheme}://{ip}:{port}" for ip in lan_list],
    })


@app.get("/api/ca-cert")
def download_ca_cert():
    cert_dir = os.path.join(os.path.dirname(__file__), "certs")
    ca_path = os.path.join(cert_dir, "haptiguide-rootCA.crt")
    if not os.path.exists(ca_path):
        return jsonify({"ok": False, "error": "Local Root CA not generated yet. Run scripts/setup_https.sh"}), 404
    return send_from_directory(cert_dir, "haptiguide-rootCA.crt", as_attachment=True, mimetype="application/x-x509-ca-cert")


@app.get("/<path:name>")
def root_static(name):
    if os.path.splitext(name)[1].lower() not in STATIC_EXT:
        abort(404)
    return send_from_directory(app.static_folder, name)


@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    origin = request.headers.get("Origin", "")
    if origin and request.path.startswith("/api/"):
        # Allow same-host / LAN / HTTPS origins for mobile PWA connectivity
        if origin.startswith(("http://192.168.", "http://10.", "http://172.", "http://localhost", "http://127.0.0.1", "https://")):
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-API-Key"
            resp.headers["Vary"] = "Origin"
    if request.path.startswith("/api/") and request.path != "/api/events":
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(404)
def handle_404(err):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": f"API endpoint not found: {request.path}"}), 404
    return err


@app.errorhandler(500)
def handle_500(err):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "Internal server error"}), 500
    return err


# ── Real-time SSE stream ───────────────────────────────────────────────────
@app.get("/api/events")
def sse_events():
    q: queue.Queue = queue.Queue(maxsize=64)
    with _sub_lock:
        _subscribers.append(q)

    def gen():
        try:
            yield "event: connected\ndata: {\"ok\": true}\n\n"
            while True:
                try:
                    msg = q.get(timeout=15)
                    yield msg
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            with _sub_lock:
                if q in _subscribers:
                    _subscribers.remove(q)

    return Response(stream_with_context(gen()), mimetype="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })


# ── Settings API ───────────────────────────────────────────────────────────
@app.get("/api/settings")
def get_settings():
    with _lock:
        return jsonify({"ok": True, "settings": dict(current_settings), "haptic_state": dict(haptic_state)})


@app.post("/api/settings")
def update_settings():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Send a JSON object"}), 400

    with _lock:
        updated = dict(current_settings)
        for k, default_val in DEFAULT_SETTINGS.items():
            if k in data:
                val = data[k]
                if isinstance(default_val, bool):
                    updated[k] = bool(val)
                elif isinstance(default_val, int):
                    try:
                        updated[k] = int(val)
                    except (TypeError, ValueError):
                        return jsonify({"ok": False, "error": f"{k} must be an integer"}), 400
                else:
                    updated[k] = str(val)

        # Clamp numeric bounds
        updated["glassIntensity"] = max(0, min(100, updated["glassIntensity"]))
        updated["cardOpacity"] = max(40, min(100, updated["cardOpacity"]))
        updated["vibrationIntensity"] = max(0, min(100, updated["vibrationIntensity"]))
        updated["pulseDuration"] = max(50, min(2000, updated["pulseDuration"]))
        updated["pollInterval"] = max(500, min(30000, updated["pollInterval"]))
        updated["connectionTimeout"] = max(2000, min(60000, updated["connectionTimeout"]))
        updated["batteryThreshold"] = max(5, min(50, updated["batteryThreshold"]))

        haptic_changed = (
            updated["vibrationIntensity"] != current_settings["vibrationIntensity"]
            or updated["pulseDuration"] != current_settings["pulseDuration"]
        )
        current_settings.clear()
        current_settings.update(updated)
        _save_settings_to_db(current_settings)

        online = _is_online_locked()
        cmd = None
        if haptic_changed:
            cmd = _queue_haptic_command_locked("CONFIG_SYNC", ["M1", "M2", "M3", "M4"], online)

        return jsonify({
            "ok": True,
            "settings": dict(current_settings),
            "esp32_online": online,
            "haptic_sync": {
                "status": haptic_state["ack_status"],
                "command": cmd,
                "applied_intensity": haptic_state["applied_intensity"],
                "applied_duration_ms": haptic_state["applied_duration_ms"],
            },
        })


# ── Navigation APIs (A* + Dynamic Rerouting) ───────────────────────────────
@app.get("/api/floors")
def list_floors():
    return jsonify({"ok": True, "floors": get_floors_metadata()})


@app.get("/api/navigation/route")
def get_route():
    floor = request.args.get("floor", nav_state.get("floor", "Floor 2"))
    if floor not in FLOORS:
        floor = "Floor 2"
    dest = request.args.get("destination", nav_state["destination_key"])
    default_start = FLOORS[floor]["start"]
    try:
        sx = float(request.args.get("start_x", default_start[0]))
        sy = float(request.args.get("start_y", default_start[1]))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid start coordinates"}), 400

    with _lock:
        result = engine.compute_astar_route(dest, (sx, sy), floor=floor)
        obstacles = [
            {"id": o.id, "x": o.x, "y": o.y, "radius_px": o.radius_px, "source": o.source}
            for o in engine.obstacles
        ]
    status_code = 200 if result.get("ok") else 400
    return jsonify({**result, "obstacles": obstacles}), status_code


@app.post("/api/navigation/start")
def start_navigation():
    data = request.get_json(silent=True) or {}
    floor = data.get("floor", nav_state.get("floor", "Floor 2"))
    if floor not in FLOORS:
        floor = "Floor 2"
    dest = data.get("destination", nav_state["destination_key"])
    start_pt = data.get("start") or list(FLOORS[floor]["start"])
    if not isinstance(start_pt, (list, tuple)) or len(start_pt) != 2:
        return jsonify({"ok": False, "error": "start must be [x, y]"}), 400

    with _lock:
        route = engine.compute_astar_route(dest, (float(start_pt[0]), float(start_pt[1])), floor=floor)
        if not route.get("ok"):
            return jsonify(route), 400

        nav_state.update({
            "active": True,
            "floor": floor,
            "destination_key": dest,
            "destination_name": route["destination_name"],
            "start": route["start"],
            "user_pos": list(route["start"]),
            "route": route,
            "blocked_route": None,
            "alternative_route": None,
            "status": "active",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "obstacle_count": 0,
            "reroute_count": 0,
            "has_stairs": route["has_stairs"],
        })
        online = _is_online_locked()
        first_step = route["steps"][0] if route["steps"] else None
        nav_state["direction"] = (
            "STAIRS_AHEAD" if route["has_stairs"]
            else ("GO_STRAIGHT" if nav_state["user_heading"] is not None else "PREVIEW")
        )
        _queue_haptic_command_locked("GO_STRAIGHT", ["M2"], online)
        payload = {
            "ok": True,
            "navigation": dict(nav_state),
            "first_step": first_step,
            "esp32_online": online,
        }
    _emit_event("navigation_started", payload)
    return jsonify(payload)


@app.post("/api/navigation/stop")
def stop_navigation():
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "stopped"))
    with _lock:
        was_active = nav_state["active"]
        nav_state["active"] = False
        nav_state["status"] = reason
        nav_state["direction"] = "STOP"
        online = _is_online_locked()
        _queue_haptic_command_locked("STOP", ["M1", "M2", "M3", "M4"], online)
        payload = {"ok": True, "was_active": was_active, "navigation": dict(nav_state)}
    _emit_event("navigation_updated", payload)
    return jsonify(payload)


def _perform_reroute_locked(reason: str = "obstacle") -> dict:
    floor = nav_state.get("floor", "Floor 2")
    dest = nav_state["destination_key"]
    pos = tuple(nav_state["user_pos"])
    old_route = nav_state["route"]
    new_route = engine.compute_astar_route(dest, pos, floor=floor)
    if not new_route.get("ok"):
        nav_state["active"] = False
        nav_state["status"] = "blocked"
        nav_state["direction"] = "PATH_BLOCKED"
        nav_state["blocked_route"] = old_route["points"] if old_route else None
        nav_state["alternative_route"] = None
        _queue_haptic_command_locked("PATH_BLOCKED", ["M1", "M2", "M3", "M4"], _is_online_locked())
        return {"ok": False, "no_path": True, "error": new_route.get("error"), "navigation": dict(nav_state)}

    nav_state["blocked_route"] = old_route["points"] if old_route else None
    nav_state["alternative_route"] = new_route["points"]
    nav_state["route"] = new_route
    nav_state["reroute_count"] += 1
    nav_state["status"] = "rerouted"
    nav_state["has_stairs"] = new_route["has_stairs"]
    _queue_haptic_command_locked("REROUTE", ["M1", "M3"], _is_online_locked())
    return {"ok": True, "rerouted": True, "reason": reason, "route": new_route, "navigation": dict(nav_state)}


@app.post("/api/navigation/reroute")
def reroute_navigation():
    data = request.get_json(silent=True) or {}
    with _lock:
        if "user_pos" in data and isinstance(data["user_pos"], list) and len(data["user_pos"]) == 2:
            nav_state["user_pos"] = [float(data["user_pos"][0]), float(data["user_pos"][1])]
        result = _perform_reroute_locked(reason=str(data.get("reason", "manual")))
    if result.get("ok"):
        _emit_event("navigation_rerouted", result)
    else:
        _emit_event("obstacle_detected", result)
    return jsonify(result), (200 if result.get("ok") else 409)


@app.get("/api/navigation/status")
def navigation_status():
    with _lock:
        engine.purge_expired_obstacles()
        obstacles = [
            {"id": o.id, "x": o.x, "y": o.y, "radius_px": o.radius_px, "source": o.source, "distance_cm": o.distance_cm}
            for o in engine.obstacles
        ]
        return jsonify({
            "ok": True,
            "navigation": dict(nav_state),
            "obstacles": obstacles,
            "haptic_state": dict(haptic_state),
        })


# ── Dynamic Obstacles API ──────────────────────────────────────────────────
@app.post("/api/obstacles/update")
def update_obstacles():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Send a JSON object"}), 400

    action = data.get("action", "add")
    with _lock:
        if action == "clear":
            engine.clear_obstacles()
            nav_state["blocked_route"] = None
            nav_state["alternative_route"] = None
            if nav_state["destination_key"] in DESTINATIONS:
                recalc = engine.compute_astar_route(nav_state["destination_key"], tuple(nav_state["user_pos"]))
                if recalc.get("ok"):
                    nav_state["route"] = recalc
            return jsonify({"ok": True, "cleared": True, "navigation": dict(nav_state)})

        try:
            ox = float(data["x"])
            oy = float(data["y"])
            radius = float(data.get("radius_px", 24.0))
            ttl = float(data.get("ttl_s", 30.0))
        except (KeyError, TypeError, ValueError):
            return jsonify({"ok": False, "error": "x and y numeric coordinates required"}), 400

        obs = engine.add_obstacle(ox, oy, radius_px=radius, ttl_s=ttl, source=str(data.get("source", "map")))
        nav_state["obstacle_count"] += 1

        reroute_result = None
        if nav_state["route"] and engine.route_affected_by_obstacle(nav_state["route"]["points"], obs.x, obs.y, obs.radius_px):
            reroute_result = _perform_reroute_locked(reason="obstacle_on_route")

        obstacles = [
            {"id": o.id, "x": o.x, "y": o.y, "radius_px": o.radius_px, "source": o.source}
            for o in engine.obstacles
        ]

    obs_payload = {"obstacle": {"id": obs.id, "x": obs.x, "y": obs.y, "radius_px": obs.radius_px}, "obstacles": obstacles}
    _emit_event("obstacle_detected", obs_payload)
    if reroute_result and reroute_result.get("ok"):
        _emit_event("navigation_rerouted", reroute_result)

    return jsonify({"ok": True, **obs_payload, "reroute": reroute_result, "navigation": dict(nav_state)})


# ── ESP32 Telemetry & Device Status ────────────────────────────────────────
@app.post("/api/telemetry")
def receive_telemetry():
    global last_seen, _was_online
    if API_KEY and not hmac.compare_digest(request.headers.get("X-API-Key", ""), API_KEY):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Send a JSON object"}), 400

    distance = data.get("distance_cm")
    left_cm = data.get("left_cm")
    right_cm = data.get("right_cm")
    battery = data.get("battery")
    obstacle = data.get("obstacle", False)
    wifi_ip = data.get("wifi_ip")
    heading_deg = data.get("heading_deg")
    pos_x = data.get("pos_x")
    pos_y = data.get("pos_y")
    ack_id = data.get("ack_command_id")

    if distance is not None:
        try:
            distance = float(distance)
            if not 0 <= distance < 1e6:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "distance_cm must be a non-negative number"}), 400

    if battery is not None:
        try:
            battery = int(battery)
            if not 0 <= battery <= 100:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "battery must be an integer from 0 to 100"}), 400

    if not isinstance(obstacle, bool):
        return jsonify({"ok": False, "error": "obstacle must be true or false"}), 400

    if heading_deg is not None:
        try:
            heading_deg = float(heading_deg) % 360.0
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "heading_deg must be a number"}), 400

    now = datetime.now(timezone.utc)
    just_connected = False
    reroute_result = None
    ack_event = None

    with _lock:
        was_online = _is_online_locked()
        latest_data.update({
            "distance_cm": distance,
            "left_cm": float(left_cm) if left_cm is not None else latest_data.get("left_cm"),
            "right_cm": float(right_cm) if right_cm is not None else latest_data.get("right_cm"),
            "battery": battery,
            "obstacle": obstacle,
            "wifi_ip": str(wifi_ip)[:64] if wifi_ip else latest_data.get("wifi_ip"),
            "heading_deg": heading_deg,
            "pos_x": float(pos_x) if pos_x is not None else latest_data.get("pos_x"),
            "pos_y": float(pos_y) if pos_y is not None else latest_data.get("pos_y"),
            "updated_at": now.isoformat(),
        })
        last_seen = now
        just_connected = not was_online
        _was_online = True

        # Update real localization / heading if provided
        if pos_x is not None and pos_y is not None:
            nav_state["user_pos"] = [float(pos_x), float(pos_y)]
        if heading_deg is not None:
            nav_state["user_heading"] = heading_deg
            nav_state["heading_source"] = "imu"
            if nav_state["route"] and nav_state["route"].get("steps"):
                next_h = nav_state["route"]["steps"][0]["heading_deg"]
                dir_code, _ = classify_relative_direction(heading_deg, next_h)
                nav_state["direction"] = dir_code

        # Process ESP32 command acknowledgment
        if ack_id is not None and haptic_state["pending_for_esp32"] and int(ack_id) == haptic_state["pending_for_esp32"]["id"]:
            acked = haptic_state["pending_for_esp32"]
            haptic_state["pending_for_esp32"] = None
            haptic_state["acknowledged_id"] = acked["id"]
            haptic_state["ack_status"] = "acknowledged"
            haptic_state["applied_intensity"] = acked["intensity"]
            haptic_state["applied_duration_ms"] = acked["duration_ms"]
            ack_event = dict(acked)

        # Sensor obstacle confirmation & dynamic rerouting
        if engine.should_process_sensor_obstacle(obstacle, distance):
            if nav_state["active"] and nav_state["route"]:
                ox, oy = engine.project_obstacle_ahead(
                    nav_state["route"]["points"],
                    tuple(nav_state["user_pos"]),
                    distance,
                )
                engine.add_obstacle(ox, oy, radius_px=24.0, ttl_s=25.0, source="esp32", distance_cm=distance)
                nav_state["obstacle_count"] += 1
                reroute_result = _perform_reroute_locked(reason="esp32_sensor")

        snapshot = dict(latest_data)
        pending_cmd = haptic_state["pending_for_esp32"]

    if just_connected:
        _emit_event("device_connected", {"wifi_ip": snapshot["wifi_ip"]})
    if ack_event:
        _emit_event("haptic_command_acknowledged", {"command": ack_event})
    if reroute_result:
        if reroute_result.get("ok"):
            _emit_event("navigation_rerouted", reroute_result)
        else:
            _emit_event("obstacle_detected", reroute_result)

    return jsonify({
        "ok": True,
        "received": snapshot,
        "pending_command": pending_cmd,
        "haptic_config": {
            "intensity": current_settings["vibrationIntensity"],
            "duration_ms": current_settings["pulseDuration"],
        },
    })


@app.get("/api/telemetry")
def get_telemetry():
    global _was_online
    with _lock:
        snapshot = dict(latest_data)
        online = _is_online_locked()
        just_disconnected = _was_online and not online
        if just_disconnected:
            _was_online = False
        obstacles = [
            {"id": o.id, "x": o.x, "y": o.y, "radius_px": o.radius_px, "source": o.source, "distance_cm": o.distance_cm}
            for o in engine.obstacles
        ]
        h_state = dict(haptic_state)
        n_state = dict(nav_state)

    if just_disconnected:
        _emit_event("device_disconnected", {"device": "ESP32 Offline"})

    return jsonify({
        **snapshot,
        "connected": online,
        "device": "ESP32 Online" if online else "ESP32 Offline",
        "obstacles": obstacles,
        "haptic_state": h_state,
        "navigation": n_state,
    })


@app.get("/api/device/status")
def get_device_status():
    with _lock:
        online = _is_online_locked()
        return jsonify({
            "ok": True,
            "connected": online,
            "device": "ESP32 Online" if online else "ESP32 Offline",
            "model": "ESP32-S3",
            "firmware": "HaptiGuide v1.2",
            "wifi_ip": latest_data.get("wifi_ip"),
            "battery": latest_data.get("battery"),
            "updated_at": latest_data.get("updated_at"),
            "timeout_ms": current_settings["connectionTimeout"],
            "poll_interval_ms": current_settings["pollInterval"],
            "haptic_state": dict(haptic_state),
        })


# ── Haptic Commands & Acknowledgments ──────────────────────────────────────
@app.post("/api/haptic/command")
def send_haptic_command():
    data = request.get_json(silent=True) or {}
    instruction = str(data.get("instruction", "CUSTOM"))
    motors = data.get("motors", ["M2"])
    if not isinstance(motors, list):
        return jsonify({"ok": False, "error": "motors must be a list"}), 400
    with _lock:
        online = _is_online_locked()
        cmd = _queue_haptic_command_locked(instruction, motors, online)
        return jsonify({
            "ok": online,
            "esp32_online": online,
            "command": cmd,
            "ack_status": haptic_state["ack_status"],
            "error": None if online else "ESP32 is offline; motor command was not transmitted.",
        })


@app.post("/api/haptic/ack")
def ack_haptic_command():
    data = request.get_json(silent=True) or {}
    cmd_id = data.get("command_id")
    with _lock:
        pending = haptic_state["pending_for_esp32"]
        if cmd_id is None and pending:
            cmd_id = pending["id"]
        if pending and int(cmd_id) == pending["id"]:
            haptic_state["pending_for_esp32"] = None
            haptic_state["acknowledged_id"] = pending["id"]
            haptic_state["ack_status"] = "acknowledged"
            haptic_state["applied_intensity"] = pending["intensity"]
            haptic_state["applied_duration_ms"] = pending["duration_ms"]
            acked = dict(pending)
        else:
            return jsonify({"ok": False, "error": "No matching pending command"}), 404
    _emit_event("haptic_command_acknowledged", {"command": acked})
    return jsonify({"ok": True, "acknowledged": acked, "haptic_state": dict(haptic_state)})


# ── Trip History API (SQLite) ──────────────────────────────────────────────
@app.get("/api/trips")
def list_trips():
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM trips ORDER BY id DESC LIMIT 50"
        ).fetchall()
    return jsonify({"ok": True, "trips": [dict(r) for r in rows]})


@app.post("/api/trips")
def create_trip():
    data = request.get_json(silent=True) or {}
    dest_key = str(data.get("destination_key", "e204"))
    dest_name = str(data.get("destination", DESTINATIONS.get(dest_key, {}).get("name", dest_key)))
    start_loc = str(data.get("start_location", "Classroom (E206) Corridor"))
    distance_m = float(data.get("distance_m", 0))
    duration_s = int(data.get("duration_s", 0))
    obstacle_count = int(data.get("obstacle_count", 0))
    reroute_count = int(data.get("reroute_count", 0))
    status = str(data.get("status", "Completed"))
    created_at = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """INSERT INTO trips
               (start_location, destination, destination_key, distance_m, duration_s,
                obstacle_count, reroute_count, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (start_loc, dest_name, dest_key, distance_m, duration_s,
             obstacle_count, reroute_count, status, created_at),
        )
        conn.commit()
        trip_id = cur.lastrowid

    return jsonify({
        "ok": True,
        "trip": {
            "id": trip_id,
            "start_location": start_loc,
            "destination": dest_name,
            "destination_key": dest_key,
            "distance_m": distance_m,
            "duration_s": duration_s,
            "obstacle_count": obstacle_count,
            "reroute_count": reroute_count,
            "status": status,
            "created_at": created_at,
        },
    })


@app.delete("/api/trips")
def clear_trips():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM trips")
        conn.commit()
    return jsonify({"ok": True})


def _on_vision_obstacle(det: dict) -> None:
    """Fuse confirmed YOLO front-path obstacle with active A* navigation."""
    reroute_result = None
    with _lock:
        if not nav_state["active"] or not nav_state["route"]:
            return
        # Require ultrasonic confirmation if ESP32 is online and reporting safe distance
        dist_cm = latest_data.get("distance_cm")
        if _is_online_locked() and dist_cm is not None and dist_cm > engine.config.obstacle_threshold_cm:
            return
        ox, oy = engine.project_obstacle_ahead(
            nav_state["route"]["points"],
            tuple(nav_state["user_pos"]),
            dist_cm,
        )
        engine.add_obstacle(ox, oy, radius_px=22.0, ttl_s=15.0, source=f"vision:{det.get('class')}", distance_cm=dist_cm)
        nav_state["obstacle_count"] += 1
        reroute_result = _perform_reroute_locked(reason=f"vision_{det.get('class')}")

    if reroute_result:
        if reroute_result.get("ok"):
            _emit_event("navigation_rerouted", reroute_result)
        else:
            _emit_event("obstacle_detected", reroute_result)


SNAPSHOT_DIR = os.path.join(os.path.dirname(__file__), "snapshots")
vision_mgr = CameraVisionManager(snapshot_dir=SNAPSHOT_DIR, on_confirmed_obstacle=_on_vision_obstacle)


def _check_camera_auth() -> bool:
    if not API_KEY:
        return True
    key = request.headers.get("X-API-Key") or request.args.get("key") or ""
    return hmac.compare_digest(key, API_KEY)


# ── ESP32-CAM & Local AI Vision APIs ───────────────────────────────────────
@app.get("/api/camera/status")
def camera_status():
    return jsonify(vision_mgr.get_camera_status())


@app.post("/api/camera/start")
def camera_start():
    if not _check_camera_auth():
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    if any(k in data for k in ("url", "user", "password")):
        ok, msg = vision_mgr.configure_camera(
            url=data.get("url"),
            user=data.get("user"),
            password=data.get("password"),
        )
        if not ok:
            return jsonify({"ok": False, "error": msg}), 400
    ok, msg = vision_mgr.start_stream()
    return jsonify({"ok": ok, "message": msg, "camera": vision_mgr.get_camera_status()}), (200 if ok else 400)


@app.post("/api/camera/stop")
def camera_stop():
    if not _check_camera_auth():
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    vision_mgr.stop_stream()
    return jsonify({"ok": True, "camera": vision_mgr.get_camera_status()})


@app.get("/api/camera/stream")
def camera_stream():
    if not _check_camera_auth():
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    status = vision_mgr.get_camera_status()
    if not status["running"]:
        return jsonify({"ok": False, "error": "Camera stream is not running"}), 503
    return Response(
        stream_with_context(vision_mgr.iter_mjpeg_frames()),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.post("/api/camera/snapshot")
def camera_snapshot():
    if not _check_camera_auth():
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    ok, payload = vision_mgr.capture_snapshot()
    return jsonify(payload), (200 if ok else 409)


@app.get("/api/camera/snapshots/<path:fname>")
def get_snapshot(fname):
    return send_from_directory(SNAPSHOT_DIR, fname)


@app.get("/api/vision/detections")
def vision_detections():
    return jsonify(vision_mgr.get_detections())


@app.get("/api/vision/status")
def vision_status():
    return jsonify(vision_mgr.get_vision_status())


@app.post("/api/vision/config")
def vision_config():
    if not _check_camera_auth():
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    if "camera_url" in data:
        ok, msg = vision_mgr.configure_camera(
            url=data.get("camera_url"),
            user=data.get("camera_user"),
            password=data.get("camera_pass"),
        )
        if not ok:
            return jsonify({"ok": False, "error": msg}), 400
    v_status = vision_mgr.configure_vision(data)
    return jsonify({"ok": True, "vision": v_status, "camera": vision_mgr.get_camera_status()})


if __name__ == "__main__":
    cert_dir = os.path.join(os.path.dirname(__file__), "certs")
    cert_file = os.environ.get("HAPTIGUIDE_SSL_CERT", os.path.join(cert_dir, "server.crt"))
    key_file = os.environ.get("HAPTIGUIDE_SSL_KEY", os.path.join(cert_dir, "server.key"))
    ssl_ctx = None
    if os.environ.get("DISABLE_HTTPS", "") != "1" and os.path.exists(cert_file) and os.path.exists(key_file):
        ssl_ctx = (cert_file, key_file)
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False, ssl_context=ssl_ctx)
