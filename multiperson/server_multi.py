"""Loopback-only multi-person API. It never changes or starts the single service."""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
import uuid
from http.server import ThreadingHTTPServer

import numpy as np

from engine import (AlignmentError, MultiDetector, VERSION, MAX_PEOPLE, align_pair,
                    describe_people, validate_pairs, render_person, render_original)
from server import RequestHandler, _rgba_from_payload
from protocol import ProtocolError, decode_packet, require_image_meta

PORT = int(os.environ.get("PERSON_ALIGN_MULTI_PORT", "8767"))
MODEL = Path(__file__).resolve().parent / "models" / "pose_landmarker_full.task"
MAX_PREVIEW = 2048


def checked_image(meta, payload, preview=False):
    meta = require_image_meta(meta, len(payload))
    if meta["components"] != 4 or meta["width"] * meta["height"] > 60_000_000:
        raise ProtocolError("仅支持最多 6000 万像素的 RGBA 图层。")
    if preview and max(meta["width"], meta["height"]) > MAX_PREVIEW:
        raise ProtocolError("检测预览最长边不能超过 2048 像素。")
    bounds = meta.get("bounds")
    if not isinstance(bounds, dict) or any(type(bounds.get(k)) not in (int, float) or not np.isfinite(bounds[k]) for k in ("left", "top", "right", "bottom")):
        raise ProtocolError("缺少有效的文档坐标。")
    if bounds["right"] <= bounds["left"] or bounds["bottom"] <= bounds["top"]:
        raise ProtocolError("图层边界无效。")
    return _rgba_from_payload(payload, meta), meta


class MultiApplication:
    def __init__(self, detector=None, clock=time.monotonic):
        self.detector = detector
        self.clock = clock
        self.sessions = {}
        self.lock = threading.Lock()

    def ready(self):
        if self.detector is None:
            self.detector = MultiDetector(MODEL)

    def expire(self):
        for key, value in list(self.sessions.items()):
            if self.clock() - value["created"] > 1800:
                del self.sessions[key]

    def get(self, session_id):
        self.expire()
        if not isinstance(session_id, str) or session_id not in self.sessions:
            raise AlignmentError("检测会话已过期或服务已重启，请重新检测人物。")
        return self.sessions[session_id]

    def detect(self, header, payload):
        count = header.get("personCount", 4)
        if type(count) is not int or count not in {2, 3, 4}:
            raise ProtocolError("多人检测人数只能选择两人、三人或四人。")
        src, sm = checked_image(header.get("source"), payload, True)
        dst, tm = checked_image(header.get("target"), payload[sm["byteLength"]:], True)
        if len(payload) != sm["byteLength"] + tm["byteLength"]:
            raise ProtocolError("检测像素长度不匹配。")
        self.ready()
        self.expire()
        # Bound memory before allocating multi-person masks, including failed scans.
        while len(self.sessions) >= 1:
            del self.sessions[next(iter(self.sessions))]
        source, target = self.detector.detect(src), self.detector.detect(dst)
        sid = uuid.uuid4().hex
        self.sessions[sid] = {"created": self.clock(), "source": src, "target": dst,
                              "sourceMeta": sm, "targetMeta": tm, "sourcePeople": source,
                              "targetPeople": target, "jobs": {}, "personCount": count}
        return {"ok": True, "session": sid, "source": describe_people(src, source, "A"),
                "target": describe_people(dst, target, "B"), "maxPeople": MAX_PEOPLE,
                "personCount": count,
                "countMismatch": len(target) != count}

    def align(self, request):
        session = self.get(request.get("session"))
        source = {p.id: p for p in session["sourcePeople"]}
        target = {p.id: p for p in session["targetPeople"]}
        pairs = validate_pairs(request.get("pairs"), request.get("strategy"), source, target)
        if len(pairs) > session["personCount"]:
            raise AlignmentError("配对数量超过所选人数，请减少配对或修改人数后重新检测。")
        priority = request.get("priority", "face")
        if priority not in {"face", "silhouette"}:
            raise AlignmentError("不支持的对齐优先级。")
        session["jobs"].clear()
        results = []
        for pair in pairs:
            try:
                fit = align_pair(session["source"], session["target"],
                                 session["sourceMeta"]["bounds"], session["targetMeta"]["bounds"],
                                 source[pair["source"]], target[pair["target"]], priority,
                                 request.get("mode", "auto"))
                job = uuid.uuid4().hex
                session["jobs"][job] = {"pair": pair, "matrix": fit["matrix"]}
                low = fit.get("confidence", 0) < .7 or bool(fit.get("headPoseMismatch") or fit.get("silhouetteMismatch"))
                results.append({"ok": True, **pair, "job": job, **fit, "lowConfidence": low})
            except AlignmentError as exc:
                results.append({"ok": False, **pair, "error": str(exc)})
        return {"ok": True, "results": results}

    def render(self, header, payload):
        output_mode = header.get("outputMode", "original")
        if output_mode not in ("original", "cutout"):
            raise ProtocolError("不支持的多人输出方式，请选择原图对齐或抠出对齐。")
        session = self.get(header.get("session"))
        job_id = header.get("job")
        if not isinstance(job_id, str) or job_id not in session["jobs"]:
            raise AlignmentError("对齐结果已失效，请重新执行配对对齐。")
        image, meta = checked_image(header.get("source"), payload)
        if meta["byteLength"] != len(payload):
            raise ProtocolError("输出像素长度不匹配。")
        expected = session["sourceMeta"]["bounds"]
        if any(abs(meta["bounds"][k] - expected[k]) > 1.01 for k in expected):
            raise AlignmentError("原图层边界已改变，请重新检测。")
        job = session["jobs"][job_id]
        if output_mode == "original":
            result, bounds = render_original(image, meta["bounds"], job["matrix"],
                                             header.get("document"), header.get("interpolation", "lanczos"))
            return {"ok": True, "outputMode": output_mode, "width": result.shape[1], "height": result.shape[0],
                    "byteLength": result.size, "components": 4, "bounds": bounds}, result.tobytes()
        person = next(p for p in session["sourcePeople"] if p.id == job["pair"]["source"])
        # Masks use preview sourceBounds, which may differ by a pyramid rounding pixel.
        height, width = image.shape[:2]
        from cv2 import warpAffine, INTER_LINEAR
        mask = person.pose.mask
        sx = (expected["right"] - expected["left"]) / mask.shape[1]
        sy = (expected["bottom"] - expected["top"]) / mask.shape[0]
        mapped_mask = warpAffine(mask, np.array([[sx, 0, expected["left"]-meta["bounds"]["left"]+(sx-1)/2],
                                               [0, sy, expected["top"]-meta["bounds"]["top"]+(sy-1)/2]]),
                                (width, height), flags=INTER_LINEAR)
        result, bounds = render_person(image, meta["bounds"], mapped_mask, job["matrix"],
                                       header.get("document"), header.get("interpolation", "lanczos"))
        return {"ok": True, "outputMode": output_mode, "width": result.shape[1], "height": result.shape[0],
                "byteLength": result.size, "components": 4, "bounds": bounds}, result.tobytes()


class MultiHandler(RequestHandler):
    server_version = "PersonAlignMulti/2.0.0"

    def setup(self):
        super().setup()
        self.connection.settimeout(180)

    def do_GET(self):
        if self.path != "/health":
            self._json(404, {"ok": False, "error": "Not found"})
            return
        try:
            with self.server.application.lock:
                self.server.application.ready()
            self._json(200, {"ok": True, "version": VERSION, "service": "PersonAlignMulti", "port": PORT})
        except Exception as exc:
            self._json(503, {"ok": False, "error": str(exc)})

    def do_POST(self):
        try:
            if self.path not in {"/multi/detect", "/multi/align", "/multi/render", "/multi/release"}:
                self._json(404, {"ok": False, "error": "Not found"})
                return
            body = self._read_body()
            app = self.server.application
            # MediaPipe graphs and sessions are not shared across concurrent calls.
            with app.lock:
                if self.path in {"/multi/align", "/multi/release"}:
                    request = json.loads(body)
                    if not isinstance(request, dict):
                        raise ProtocolError("请求必须是 JSON 对象。")
                    if self.path == "/multi/release":
                        sid = request.get("session")
                        if isinstance(sid, str):
                            app.sessions.pop(sid, None)
                        result = {"ok": True}
                    else:
                        result = app.align(request)
                    self._json(200, result)
                else:
                    header, payload = decode_packet(body)
                    if self.path == "/multi/detect":
                        self._json(200, app.detect(header, payload))
                    else:
                        header, payload = app.render(header, payload)
                        self._packet(200, header, payload)
        except (ProtocolError, AlignmentError, ValueError, TypeError, KeyError) as exc:
            self._json(422, {"ok": False, "error": str(exc)})
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self._json(500, {"ok": False, "error": f"多人服务错误：{exc}"})


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), MultiHandler)
    server.daemon_threads = True
    server.application = MultiApplication()
    print(f"PersonAlignMulti {VERSION}: http://127.0.0.1:{PORT}", flush=True)
    print("多人服务独立运行，单人 1.0.10 不受影响。关闭窗口即停止多人服务。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
