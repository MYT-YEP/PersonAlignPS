"""Local HTTP service used by the Photoshop UXP panel."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import threading
import traceback
from typing import Any

import numpy as np

from alignment import (
    AlignmentError,
    MediaPipePoseEstimator,
    align_people,
    warp_rgba,
)
from protocol import ProtocolError, decode_packet, encode_packet, require_image_meta


HOST = os.environ.get("PERSON_ALIGN_HOST", "127.0.0.1")
PORT = int(os.environ.get("PERSON_ALIGN_PORT", "8765"))
MAX_REQUEST_BYTES = 600 * 1024 * 1024
VERSION = "1.0.10"


class EstimatorHolder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._estimator: MediaPipePoseEstimator | None = None

    def get(self) -> MediaPipePoseEstimator:
        with self._lock:
            if self._estimator is None:
                self._estimator = MediaPipePoseEstimator()
            return self._estimator


ESTIMATOR = EstimatorHolder()


def _rgba_from_payload(payload: bytes, meta: dict[str, Any]) -> np.ndarray:
    length = int(meta["byteLength"])
    require_image_meta(meta, len(payload))
    array = np.frombuffer(payload[:length], dtype=np.uint8)
    image = array.reshape(meta["height"], meta["width"], meta["components"])
    if meta["components"] == 4:
        return image.copy()
    if meta["components"] == 3:
        alpha = np.full((meta["height"], meta["width"], 1), 255, dtype=np.uint8)
        return np.concatenate([image, alpha], axis=2)
    raise ProtocolError("Only RGB and RGBA images are supported")


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "PersonAlignService/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stdout.write(
            f"[{self.log_date_time_string()}] {self.client_address[0]} {fmt % args}\n"
        )
        sys.stdout.flush()

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _json(self, status: int, value: dict[str, Any]) -> None:
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _packet(self, status: int, header: dict[str, Any], payload: bytes) -> None:
        data = encode_packet(header, payload)
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        if self.path != "/health":
            self._json(404, {"ok": False, "error": "Not found"})
            return
        try:
            ESTIMATOR.get()
        except AlignmentError as exc:
            self._json(422, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:  # pragma: no cover - environment boundary
            traceback.print_exc()
            self._json(
                500,
                {
                    "ok": False,
                    "error": f"关键点模型加载失败：{exc}",
                },
            )
            return
        self._json(
            200,
            {
                "ok": True,
                "version": VERSION,
                "service": "人物自动对齐",
                "python": sys.version.split()[0],
                "estimatorReady": True,
            },
        )

    def _read_body(self) -> bytes:
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ProtocolError("Invalid Content-Length") from exc
        if content_length <= 0:
            raise ProtocolError("Request body is empty")
        if content_length > MAX_REQUEST_BYTES:
            raise ProtocolError("Request body exceeds 600 MB")
        body = self.rfile.read(content_length)
        if len(body) != content_length:
            raise ProtocolError("Request body is truncated")
        return body

    def do_POST(self) -> None:
        try:
            if self.path == "/align":
                self._handle_align()
            elif self.path == "/warp":
                self._handle_warp()
            elif self.path == "/client-log":
                self._handle_client_log()
            else:
                self._json(404, {"ok": False, "error": "Not found"})
        except (ProtocolError, AlignmentError) as exc:
            self._json(422, {"ok": False, "error": str(exc)})
        except Exception as exc:  # pragma: no cover - last-resort service boundary
            traceback.print_exc()
            self._json(500, {"ok": False, "error": f"服务内部错误：{exc}"})

    def _handle_client_log(self) -> None:
        try:
            event = json.loads(self._read_body().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProtocolError("Invalid client diagnostic payload") from exc
        if not isinstance(event, dict):
            raise ProtocolError("Invalid client diagnostic payload")
        phase = str(event.get("phase", "unknown"))
        message = str(event.get("message", "unknown"))
        stack = str(event.get("stack", "")).strip()
        print(f"[UXP] {phase}: {message}", flush=True)
        if stack:
            print(stack, flush=True)
        self._json(200, {"ok": True})

    def _handle_align(self) -> None:
        header, payload = decode_packet(self._read_body())
        source_meta = require_image_meta(header.get("source"), len(payload))
        source_length = int(source_meta["byteLength"])
        target_payload = payload[source_length:]
        target_meta = require_image_meta(header.get("target"), len(target_payload))

        source = _rgba_from_payload(payload, source_meta)
        target = _rgba_from_payload(target_payload, target_meta)
        result = align_people(
            source,
            target,
            source_meta["bounds"],
            target_meta["bounds"],
            str(header.get("mode", "auto")),
            ESTIMATOR.get(),
            priority=str(header.get("priority", "smart")),
        )
        print(
            "[ALIGN] "
            f"method={result.get('alignmentMethod')} "
            f"face_detection={result.get('faceDetectionMethod')} "
            f"priority={result.get('priorityRequested', 'smart')} "
            f"used={result.get('priorityUsed', 'unknown')} "
            f"fallback={result.get('priorityFallback', False)} "
            f"model={result.get('model')} "
            f"confidence={result.get('confidence', 0.0):.3f} "
            f"weighted_median_px={result.get('weightedMedianErrorPx', 0.0):.3f} "
            f"dense_median_px={result.get('denseMedianErrorPx', 0.0):.3f} "
            f"dense_p90_px={result.get('denseP90ErrorPx', 0.0):.3f} "
            f"dense_inliers={result.get('denseInlierCount', 0)} "
            f"contour_trimmed_px="
            f"{result.get('contourTrimmedMeanErrorPx', 0.0):.3f} "
            f"contour_normalized="
            f"{result.get('contourNormalizedError', 0.0):.5f} "
            f"contour_shift={result.get('contourShiftPx')} "
            f"median_px={result.get('medianErrorPx', 0.0):.3f} "
            f"silhouette_mismatch={result.get('silhouetteMismatch', False)} "
            f"face_refined={result.get('refinementApplied', False)} "
            f"contour_refined="
            f"{result.get('contourRefinementApplied', False)}",
            flush=True,
        )
        self._json(200, {"ok": True, **result})

    def _handle_warp(self) -> None:
        header, payload = decode_packet(self._read_body())
        source_meta = require_image_meta(header.get("source"), len(payload))
        source = _rgba_from_payload(payload, source_meta)
        matrix = np.asarray(header.get("matrix"), dtype=np.float64)
        document = header.get("document")
        if not isinstance(document, dict):
            raise ProtocolError("Document metadata is missing")
        for key in ("width", "height"):
            if not isinstance(document.get(key), int) or document[key] <= 0:
                raise ProtocolError(f"Document field '{key}' is invalid")

        result, output_bounds = warp_rgba(
            source,
            matrix,
            source_meta["bounds"],
            document,
            str(header.get("interpolation", "lanczos")),
        )
        output_header = {
            "ok": True,
            "width": output_bounds["width"],
            "height": output_bounds["height"],
            "components": 4,
            "byteLength": int(result.size),
            "bounds": output_bounds,
        }
        self._packet(200, output_header, result.tobytes())


def main() -> None:
    os.chdir(Path(__file__).resolve().parent)
    server = ThreadingHTTPServer((HOST, PORT), RequestHandler)
    print(f"人物自动对齐服务 {VERSION} 已启动：http://{HOST}:{PORT}")
    print("保持此窗口开启，然后在 Photoshop 插件面板中操作。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
