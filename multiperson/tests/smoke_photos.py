"""Test operator-selected photo pairs against a disposable real service."""
import argparse
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import cv2
import numpy as np

from smoke_server import ROOT, load, meta, encode_packet, decode_packet


def save(path, rgba):
    ok, encoded = cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    assert ok
    path.write_bytes(encoded.tobytes())


def preview(image):
    factor = min(1., 2048 / max(image.shape[:2]))
    scaled = cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    info = meta(scaled)
    info["bounds"] = meta(image)["bounds"]
    return scaled, info


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--source-id", type=int)
    parser.add_argument("--target-id", type=int)
    parser.add_argument("--output-modes", nargs="+", choices=("original", "cutout"), default=["original", "cutout"])
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    source, target = load(args.source), load(args.target)
    src, sm = preview(source)
    dst, tm = preview(target)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, PERSON_ALIGN_PORT=str(port), PERSON_ALIGN_HOST="127.0.0.1")
    command = [str(args.exe)] if args.exe else [sys.executable, str(ROOT/"service/server_unified.py")]
    with (args.output/"service.log").open("w", encoding="utf-8") as stream:
        proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=stream, stderr=stream,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        def request(endpoint, body=None):
            try:
                with urlopen(Request(f"http://127.0.0.1:{port}"+endpoint, data=body), timeout=180) as response:
                    return response.read()
            except HTTPError as exc:
                raise RuntimeError(exc.read().decode("utf-8")) from exc
        try:
            for _ in range(80):
                if proc.poll() is not None:
                    raise RuntimeError("Service exited; check service.log")
                try:
                    health = json.loads(request("/health"))
                    break
                except OSError:
                    time.sleep(.5)
            else:
                raise RuntimeError("Service startup timeout")
            assert health["version"] == (ROOT/"VERSION").read_text().strip()
            scan = json.loads(request("/multi/detect", encode_packet({"source": sm, "target": tm,
                                "personCount": 2}, src.tobytes()+dst.tobytes())))
            (args.output/"scan.json").write_text(json.dumps(scan, ensure_ascii=False), encoding="utf-8")
            summary = {"health": health, "sourceSize": list(source.shape), "targetSize": list(target.shape),
                       "countMismatch": scan["countMismatch"]}
            for key in ("source", "target"):
                description = scan[key]
                (args.output/f"{key}-overview.png").write_bytes(base64.b64decode(description["overview"].split(",", 1)[1]))
                summary[key] = [{k: v for k, v in p.items() if k != "thumbnail"} for p in description["people"]]
                for person in description["people"]:
                    (args.output/f"{key}-{person['id']}.png").write_bytes(base64.b64decode(person["thumbnail"].split(",", 1)[1]))
            print(json.dumps(summary, ensure_ascii=False), flush=True)
            if args.source_id is not None and args.target_id is not None:
                summary["fits"] = {}
                for priority in ("face", "silhouette"):
                    fitted = json.loads(request("/multi/align", json.dumps({"session": scan["session"],
                        "pairs": [{"source": args.source_id, "target": args.target_id}], "strategy": "operator",
                        "priority": priority, "mode": "auto"}).encode()))
                    assert len(fitted["results"]) == 1
                    result = fitted["results"][0]
                    summary["fits"][priority] = result
                    print(json.dumps({"priority": priority, "fit": result}, ensure_ascii=False), flush=True)
                    if not result["ok"]:
                        continue
                    if args.baseline:
                        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
                        np.testing.assert_allclose(result["matrix"], baseline["fits"][priority]["matrix"], atol=1e-10, rtol=0)
                    result["renders"] = {}
                    for output_mode in args.output_modes:
                        header, payload = decode_packet(request("/multi/render", encode_packet({"session": scan["session"],
                            "job": result["job"], "source": meta(source), "document": {"width": target.shape[1],
                            "height": target.shape[0]}, "interpolation": "lanczos", "outputMode": output_mode}, source.tobytes())))
                        assert header["ok"] and len(payload) == header["byteLength"] and header["outputMode"] == output_mode
                        rendered = np.frombuffer(payload, np.uint8).reshape(header["height"], header["width"], 4)
                        assert np.any(rendered[:, :, 3] > 0)
                        if output_mode == "original":
                            from alignment import warp_rgba
                            expected, expected_bounds = warp_rgba(source, np.asarray(result["matrix"]), meta(source)["bounds"],
                                {"width": target.shape[1], "height": target.shape[0]}, "lanczos")
                            assert header["bounds"] == expected_bounds
                            np.testing.assert_array_equal(rendered, expected)
                        save(args.output/f"{priority}-{output_mode}-layer.png", rendered)
                        bounds = header["bounds"]
                        canvas = target.copy()
                        x, y = int(bounds["left"]), int(bounds["top"])
                        roi = canvas[y:y+header["height"], x:x+header["width"]]
                        alpha = rendered[:, :, 3:4].astype(np.float32)/255 * .5
                        roi[:, :, :3] = np.rint(roi[:, :, :3]*(1-alpha)+rendered[:, :, :3]*alpha).astype(np.uint8)
                        save(args.output/f"{priority}-{output_mode}-overlay.png", canvas)
                        result["renders"][output_mode] = {"bounds": bounds, "alphaPixels": int(np.count_nonzero(rendered[:, :, 3]))}
                    if {"original", "cutout"} <= result["renders"].keys():
                        assert result["renders"]["original"]["alphaPixels"] >= result["renders"]["cutout"]["alphaPixels"]
            (args.output/"report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()
