import hmac
import os
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from flask import Flask, Response, abort, jsonify, render_template, request, send_from_directory, stream_with_context

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024  # telemetry bodies are tiny; reject anything larger

# Set TELEMETRY_API_KEY in the hosting dashboard. When set, the ESP32 must send it
# in the X-API-Key header. When empty (local testing only), no key is required.
API_KEY = os.environ.get("TELEMETRY_API_KEY", "")
ONLINE_WINDOW_S = 5

_lock = threading.Lock()
latest_data = {
    "distance_cm": None,
    "battery": None,
    "obstacle": False,
    "wifi_ip": None,
    "updated_at": None,
}
last_seen = None
_haptic_queue = []
_HAPTIC_DIRECTIONS = {"left", "straight", "forward", "right", "back", "stop"}

_cam_lock = threading.Lock()
_cam_state = {
    "url": os.environ.get("ESP32_CAM_URL", "").strip(),
    "running": False,
    "connected": False,
    "last_error": None,
}

STATIC_EXT = {".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".ico", ".webp"}


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/healthz")
def healthz():
    return "ok", 200


# Lets index.html reference files as "app.js" or "/static/app.js" - both work.
@app.get("/<path:name>")
def root_static(name):
    if os.path.splitext(name)[1].lower() not in STATIC_EXT:
        abort(404)
    return send_from_directory(app.static_folder, name)


@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/telemetry")
def receive_telemetry():
    global last_seen
    if API_KEY and not hmac.compare_digest(request.headers.get("X-API-Key", ""), API_KEY):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Send a JSON object"}), 400

    distance = data.get("distance_cm")
    battery = data.get("battery")
    obstacle = data.get("obstacle", False)
    wifi_ip = data.get("wifi_ip")

    if distance is not None:
        try:
            distance = float(distance)
            if not 0 <= distance < 1e6:  # also rejects NaN/inf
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

    now = datetime.now(timezone.utc)
    with _lock:
        latest_data.update({
            "distance_cm": distance,
            "battery": battery,
            "obstacle": obstacle,
            "wifi_ip": str(wifi_ip)[:64] if wifi_ip else None,
            "updated_at": now.isoformat(),
        })
        last_seen = now
        snapshot = dict(latest_data)
    return jsonify({"ok": True, "received": snapshot})


@app.get("/api/telemetry")
def get_telemetry():
    with _lock:
        snapshot = dict(latest_data)
        seen = last_seen
    online = bool(seen and (datetime.now(timezone.utc) - seen).total_seconds() <= ONLINE_WINDOW_S)
    return jsonify({
        **snapshot,
        "connected": online,
        "device": "ESP32 Online" if online else "ESP32 Offline",
    })


# Dashboard -> queue -> ESP32 polling. The ESP32 authenticates with the same
# TELEMETRY_API_KEY used for telemetry. Commands expire quickly and the queue
# is bounded so stale demo instructions cannot accumulate.
@app.post("/api/haptic")
def queue_haptic():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Send a JSON object"}), 400
    direction = str(data.get("direction", "")).strip().lower()
    if direction not in _HAPTIC_DIRECTIONS:
        return jsonify({"ok": False, "error": "Invalid direction"}), 400
    if direction == "straight":
        direction = "forward"
    now = datetime.now(timezone.utc)
    with _lock:
        if direction == "stop":
            _haptic_queue.clear()
        _haptic_queue.append({"direction": direction, "created_at": now.timestamp()})
        del _haptic_queue[:-8]
    return jsonify({"ok": True, "queued": direction})


@app.get("/api/haptic/next")
def next_haptic():
    if API_KEY and not hmac.compare_digest(request.headers.get("X-API-Key", ""), API_KEY):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    now = datetime.now(timezone.utc).timestamp()
    with _lock:
        # Discard commands older than 3 seconds; return one command per poll.
        while _haptic_queue and now - _haptic_queue[0]["created_at"] > 3:
            _haptic_queue.pop(0)
        item = _haptic_queue.pop(0) if _haptic_queue else None
    return jsonify({"ok": True, "command": item["direction"] if item else None})


# ── ESP32-CAM Live Stream Integration ──────────────────────────────────────
def _valid_cam_url(url: str) -> bool:
    p = urllib.parse.urlparse(url.strip())
    return p.scheme in ("http", "https") and bool(p.hostname)


@app.get("/api/camera/status")
def camera_status():
    with _cam_lock:
        return jsonify({"ok": True, **_cam_state})


@app.post("/api/camera/start")
def camera_start():
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    with _cam_lock:
        if url:
            if not _valid_cam_url(url):
                return jsonify({"ok": False, "error": "Invalid ESP32-CAM URL (use http://<IP>:81/stream)"}), 400
            _cam_state["url"] = url
        if not _cam_state["url"]:
            return jsonify({"ok": False, "error": "Enter ESP32-CAM stream URL first"}), 400
        _cam_state["running"] = True
        _cam_state["last_error"] = None
        snap = dict(_cam_state)
    return jsonify({"ok": True, "camera": snap})


@app.post("/api/camera/stop")
def camera_stop():
    with _cam_lock:
        _cam_state["running"] = False
        _cam_state["connected"] = False
        snap = dict(_cam_state)
    return jsonify({"ok": True, "camera": snap})


@app.get("/api/camera/stream")
def camera_stream():
    with _cam_lock:
        url = _cam_state["url"]
        running = _cam_state["running"]
    if not running or not url:
        return jsonify({"ok": False, "error": "Camera stream not started"}), 503

    def proxy_mjpeg():
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=8) as resp:
                with _cam_lock:
                    _cam_state["connected"] = True
                    _cam_state["last_error"] = None
                buf = bytearray()
                while True:
                    with _cam_lock:
                        if not _cam_state["running"]:
                            break
                    chunk = resp.read(8192)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    while True:
                        s = buf.find(b"\xff\xd8")
                        e = buf.find(b"\xff\xd9", s + 2) if s != -1 else -1
                        if s == -1 or e == -1:
                            if len(buf) > 512 * 1024:
                                buf.clear()
                            break
                        jpg = bytes(buf[s : e + 2])
                        del buf[: e + 2]
                        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
        except Exception as exc:
            with _cam_lock:
                _cam_state["connected"] = False
                _cam_state["last_error"] = str(exc)

    return Response(
        stream_with_context(proxy_mjpeg()),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    # Local run only. In production gunicorn runs the app (see Procfile).
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
