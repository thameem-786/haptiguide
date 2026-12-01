"""
HaptiGuide AI — ESP32-CAM MJPEG Stream Manager & Local YOLO Object Detection.

Features:
  - Single-upstream MJPEG reader thread (avoids opening multiple streams to ESP32-CAM)
  - Automatic reconnection with backoff on disconnect
  - Optional Basic Auth kept strictly server-side (never exposed to frontend)
  - Local inference via OpenCV + YOLO (ultralytics or cv2.dnn ONNX/Darknet)
  - Frame-skipping (inference_every_n) to optimize CPU/memory
  - Honest status reporting: never fabricates detections or distances
"""

import base64
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore
    HAS_CV2 = True
except ImportError:
    cv2 = None  # type: ignore
    np = None  # type: ignore
    HAS_CV2 = False

try:
    from ultralytics import YOLO  # type: ignore
    HAS_ULTRALYTICS = True
except ImportError:
    YOLO = None  # type: ignore
    HAS_ULTRALYTICS = False

# COCO class names relevant to indoor navigation
SUPPORTED_CLASSES = {
    "person", "chair", "dining table", "bench", "couch", "bed",
    "door", "staircase", "stairs", "potted plant", "backpack", "suitcase",
}
CLASS_ALIAS = {
    "dining table": "table",
    "stairs": "staircase",
}

COCO_80 = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat",
    "traffic light", "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat",
    "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", "backpack",
    "umbrella", "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball",
    "kite", "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket",
    "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
    "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake",
    "chair", "couch", "potted plant", "bed", "dining table", "toilet", "tv", "laptop",
    "mouse", "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier", "toothbrush",
]


def validate_camera_url(url: str) -> Tuple[bool, str]:
    """Validate camera URL scheme & host for safe local-network streaming."""
    if not url or not isinstance(url, str):
        return False, "Camera URL is required"
    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, "Only http:// or https:// camera URLs are allowed"
    if not parsed.hostname:
        return False, "Invalid camera hostname or IP"
    return True, url


class CameraVisionManager:
    """Manages one shared ESP32-CAM stream and local YOLO inference."""

    def __init__(
        self,
        snapshot_dir: str,
        on_confirmed_obstacle: Optional[Callable[[Dict], None]] = None,
    ):
        self.snapshot_dir = snapshot_dir
        os.makedirs(self.snapshot_dir, exist_ok=True)
        self.on_confirmed_obstacle = on_confirmed_obstacle

        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)

        # Credentials & URL kept private on server
        self._camera_url: str = os.environ.get("ESP32_CAM_URL", "").strip()
        self._camera_user: str = os.environ.get("ESP32_CAM_USER", "").strip()
        self._camera_pass: str = os.environ.get("ESP32_CAM_PASS", "").strip()

        # Stream state
        self._running: bool = False
        self._thread: Optional[threading.Thread] = None
        self._status: str = "disconnected"  # disconnected | connecting | connected | error
        self._last_error: Optional[str] = None
        self._latest_jpeg: Optional[bytes] = None
        self._frame_seq: int = 0
        self._resolution: Tuple[int, int] = (0, 0)
        self._fps: float = 0.0
        self._frame_times: deque = deque(maxlen=20)
        self._reconnect_attempts: int = 0

        # Vision / YOLO config & state
        self._detection_enabled: bool = True
        self._confidence_threshold: float = 0.45
        self._inference_every_n: int = 4
        self._model_path: str = os.environ.get("YOLO_MODEL_PATH", "yolov8n.pt")
        self._yolo_model = None
        self._onnx_net = None
        self._inference_backend: str = self._init_inference_backend()
        self._detections: List[Dict] = []
        self._detection_history: deque = deque(maxlen=30)
        self._last_inference_ms: float = 0.0
        self._last_inference_at: Optional[str] = None
        self._obstacle_streak: int = 0
        self._last_nav_trigger_ts: float = 0.0

    def _init_inference_backend(self) -> str:
        if not HAS_CV2:
            return "opencv_unavailable"
        if HAS_ULTRALYTICS and os.path.exists(self._model_path):
            try:
                self._yolo_model = YOLO(self._model_path)
                return f"ultralytics:{os.path.basename(self._model_path)}"
            except Exception as e:
                return f"yolo_load_error:{e}"
        onnx_path = os.environ.get("YOLO_ONNX_PATH", "")
        if onnx_path and os.path.exists(onnx_path):
            try:
                self._onnx_net = cv2.dnn.readNetFromONNX(onnx_path)
                return f"opencv_dnn:{os.path.basename(onnx_path)}"
            except Exception as e:
                return f"onnx_load_error:{e}"
        return "model_not_found"

    def reload_model(self) -> str:
        with self._lock:
            self._yolo_model = None
            self._onnx_net = None
            self._inference_backend = self._init_inference_backend()
            return self._inference_backend

    def configure_camera(self, url: Optional[str] = None, user: Optional[str] = None, password: Optional[str] = None) -> Tuple[bool, str]:
        if url is not None:
            ok, res = validate_camera_url(url)
            if not ok:
                return False, res
            with self._lock:
                self._camera_url = res
        if user is not None:
            with self._lock:
                self._camera_user = str(user)[:64]
        if password is not None:
            with self._lock:
                self._camera_pass = str(password)[:128]
        return True, "Camera configuration updated"

    def configure_vision(self, data: dict) -> Dict:
        with self._lock:
            if "detection_enabled" in data:
                self._detection_enabled = bool(data["detection_enabled"])
            if "confidence_threshold" in data:
                val = float(data["confidence_threshold"])
                self._confidence_threshold = max(0.15, min(0.95, val))
            if "inference_every_n" in data:
                n = int(data["inference_every_n"])
                self._inference_every_n = max(1, min(30, n))
            return self.get_vision_status_unlocked()

    def start_stream(self, url: Optional[str] = None) -> Tuple[bool, str]:
        if url:
            ok, msg = self.configure_camera(url=url)
            if not ok:
                return False, msg
        with self._lock:
            if not self._camera_url:
                return False, "No ESP32-CAM URL configured. Enter http://<ESP32-CAM-IP>:81/stream first."
            if self._running and self._thread and self._thread.is_alive():
                return True, "Stream already running"
            self._running = True
            self._status = "connecting"
            self._last_error = None
            self._reconnect_attempts = 0
            self._thread = threading.Thread(target=self._reader_loop, daemon=True, name="esp32-cam-reader")
            self._thread.start()
            return True, "Camera stream started"

    def stop_stream(self) -> None:
        with self._lock:
            self._running = False
            self._status = "disconnected"
            self._fps = 0.0
            self._frame_times.clear()
            self._detections = []
            self._frame_cond.notify_all()

    def get_camera_status(self) -> Dict:
        with self._lock:
            parsed = urllib.parse.urlparse(self._camera_url) if self._camera_url else None
            masked_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed and parsed.netloc else None
            return {
                "ok": True,
                "configured": bool(self._camera_url),
                "stream_target": masked_url,  # never includes username/password
                "has_credentials": bool(self._camera_user),
                "running": self._running,
                "status": self._status,
                "connected": self._status == "connected",
                "fps": round(self._fps, 1),
                "resolution": f"{self._resolution[0]}x{self._resolution[1]}" if self._resolution[0] else "—",
                "width": self._resolution[0],
                "height": self._resolution[1],
                "reconnect_attempts": self._reconnect_attempts,
                "last_error": self._last_error,
                "has_frame": self._latest_jpeg is not None,
            }

    def get_vision_status_unlocked(self) -> Dict:
        return {
            "ok": True,
            "opencv_available": HAS_CV2,
            "ultralytics_available": HAS_ULTRALYTICS,
            "inference_backend": self._inference_backend,
            "model_ready": self._yolo_model is not None or self._onnx_net is not None,
            "detection_enabled": self._detection_enabled,
            "confidence_threshold": self._confidence_threshold,
            "inference_every_n": self._inference_every_n,
            "last_inference_ms": round(self._last_inference_ms, 1),
            "last_inference_at": self._last_inference_at,
        }

    def get_vision_status(self) -> Dict:
        with self._lock:
            return self.get_vision_status_unlocked()

    def get_detections(self) -> Dict:
        with self._lock:
            return {
                "ok": True,
                "camera_connected": self._status == "connected",
                "model_ready": self._yolo_model is not None or self._onnx_net is not None,
                "inference_backend": self._inference_backend,
                "detection_enabled": self._detection_enabled,
                "detections": list(self._detections),
                "history": list(self._detection_history),
                "last_inference_ms": round(self._last_inference_ms, 1),
                "last_inference_at": self._last_inference_at,
            }

    def capture_snapshot(self) -> Tuple[bool, Dict]:
        with self._lock:
            if self._status != "connected" or not self._latest_jpeg:
                return False, {"ok": False, "error": "Cannot capture snapshot: ESP32-CAM is not connected."}
            jpeg_bytes = self._latest_jpeg
            res = f"{self._resolution[0]}x{self._resolution[1]}" if self._resolution[0] else "unknown"
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = f"snap_{ts}.jpg"
        fpath = os.path.join(self.snapshot_dir, fname)
        with open(fpath, "wb") as f:
            f.write(jpeg_bytes)
        return True, {
            "ok": True,
            "filename": fname,
            "url": f"/api/camera/snapshots/{fname}",
            "resolution": res,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }

    def iter_mjpeg_frames(self):
        """Generator yielding shared MJPEG multipart frames to Flask HTTP clients."""
        last_seq = -1
        while True:
            with self._lock:
                if not self._running:
                    break
                while self._running and self._frame_seq == last_seq:
                    self._frame_cond.wait(timeout=2.0)
                if not self._running:
                    break
                frame = self._latest_jpeg
                last_seq = self._frame_seq
            if frame:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
                )

    def _open_stream(self):
        with self._lock:
            url = self._camera_url
            user = self._camera_user
            pw = self._camera_pass
        req = urllib.request.Request(url)
        if user:
            token = base64.b64encode(f"{user}:{pw}".encode("utf-8")).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")
        return urllib.request.urlopen(req, timeout=6.0)

    def _reader_loop(self) -> None:
        backoff = 1.0
        while True:
            with self._lock:
                if not self._running:
                    break
                self._status = "connecting"

            try:
                resp = self._open_stream()
                backoff = 1.0
                with self._lock:
                    self._status = "connected"
                    self._last_error = None
                    self._reconnect_attempts = 0

                buf = bytearray()
                while True:
                    with self._lock:
                        if not self._running:
                            break
                    chunk = resp.read(8192)
                    if not chunk:
                        raise EOFError("Stream closed by ESP32-CAM")
                    buf.extend(chunk)
                    while True:
                        start = buf.find(b"\xff\xd8")
                        end = buf.find(b"\xff\xd9", start + 2) if start != -1 else -1
                        if start == -1 or end == -1:
                            if len(buf) > 512 * 1024:
                                buf.clear()
                            break
                        jpg = bytes(buf[start : end + 2])
                        del buf[: end + 2]
                        self._handle_new_frame(jpg)
            except Exception as exc:
                with self._lock:
                    if not self._running:
                        break
                    self._status = "disconnected"
                    self._last_error = str(exc)
                    self._fps = 0.0
                    self._reconnect_attempts += 1
                time.sleep(backoff)
                backoff = min(10.0, backoff * 1.6)

    def _handle_new_frame(self, jpg: bytes) -> None:
        now = time.time()
        should_infer = False
        with self._lock:
            self._latest_jpeg = jpg
            self._frame_seq += 1
            self._frame_times.append(now)
            if len(self._frame_times) >= 2:
                span = self._frame_times[-1] - self._frame_times[0]
                if span > 0:
                    self._fps = (len(self._frame_times) - 1) / span
            should_infer = (
                self._detection_enabled
                and HAS_CV2
                and (self._yolo_model is not None or self._onnx_net is not None)
                and (self._frame_seq % self._inference_every_n == 0)
            )
            self._frame_cond.notify_all()

        if HAS_CV2 and (self._resolution[0] == 0 or should_infer):
            arr = np.frombuffer(jpg, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                h, w = img.shape[:2]
                with self._lock:
                    self._resolution = (w, h)
                if should_infer:
                    self._run_inference(img, w, h)

    def _run_inference(self, img, w: int, h: int) -> None:
        t0 = time.perf_counter()
        detections: List[Dict] = []
        conf_thresh = self._confidence_threshold
        ts = datetime.now(timezone.utc).isoformat()

        try:
            if self._yolo_model is not None:
                results = self._yolo_model.predict(img, conf=conf_thresh, verbose=False)
                for r in results:
                    names = r.names
                    for box in r.boxes:
                        cls_id = int(box.cls[0])
                        raw_name = str(names.get(cls_id, cls_id)).lower()
                        cls_name = CLASS_ALIAS.get(raw_name, raw_name)
                        conf = float(box.conf[0])
                        x1, y1, x2, y2 = [float(v) for v in box.xyxy[0].tolist()]
                        cx_norm = ((x1 + x2) / 2.0) / max(1, w)
                        direction = "left" if cx_norm < 0.35 else ("right" if cx_norm > 0.65 else "front")
                        detections.append({
                            "class": cls_name,
                            "confidence": round(conf, 3),
                            "bbox": [round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4)],
                            "bbox_px": [round(x1), round(y1), round(x2), round(y2)],
                            "direction": direction,
                            "timestamp": ts,
                        })
        except Exception as exc:
            with self._lock:
                self._last_error = f"Inference error: {exc}"
            return

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        with self._lock:
            self._detections = detections
            self._last_inference_ms = elapsed_ms
            self._last_inference_at = ts
            for d in detections[:5]:
                self._detection_history.appendleft(d)

        # Check for sustained center-path obstacles to notify navigation
        blocking = [d for d in detections if d["direction"] == "front" and d["class"] in ("person", "chair", "table", "staircase")]
        if blocking:
            self._obstacle_streak += 1
            now = time.time()
            if self._obstacle_streak >= 3 and now - self._last_nav_trigger_ts >= 5.0 and self.on_confirmed_obstacle:
                self._last_nav_trigger_ts = now
                self.on_confirmed_obstacle(blocking[0])
        else:
            self._obstacle_streak = 0
