"""Exercise the actual unified service in a disposable process on a free port."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import Request, urlopen

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "service"))
from protocol import encode_packet, decode_packet
EXPECTED_VERSION = (ROOT / "VERSION").read_text().strip()


def load(path):
    raw = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    return cv2.cvtColor(raw, cv2.COLOR_BGRA2RGBA if raw.shape[2] == 4 else cv2.COLOR_BGR2RGBA)


def meta(image):
    h, w = image.shape[:2]
    return {"width": w, "height": h, "components": 4, "byteLength": image.size,
            "bounds": {"left": 0, "top": 0, "right": w, "bottom": h}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--sample-dir", type=Path, required=True)
    parser.add_argument("--single", type=Path, required=True)
    parser.add_argument("--missing-faces-input", type=Path)
    args = parser.parse_args()
    source, target = load(args.sample_dir/"source.png"), load(args.sample_dir/"target.png")
    single = load(args.single)
    single = cv2.resize(single, None, fx=1024/max(single.shape[:2]), fy=1024/max(single.shape[:2]))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, PERSON_ALIGN_PORT=str(port), PERSON_ALIGN_HOST="127.0.0.1")
    command = [str(args.exe)] if args.exe else [sys.executable, str(ROOT/"service/server_unified.py")]
    log = args.sample_dir / ("packaged-service.log" if args.exe else "unified-service.log")
    with log.open("w", encoding="utf-8") as stream:
        proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=stream, stderr=stream,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        base = f"http://127.0.0.1:{port}"
        def request(endpoint, body=None):
            with urlopen(Request(base+endpoint, data=body), timeout=90) as response:
                return response.read()
        try:
            for _ in range(80):
                if proc.poll() is not None:
                    raise RuntimeError(f"Service exited: {log}")
                try:
                    health = json.loads(request("/health"))
                    break
                except OSError:
                    time.sleep(.5)
            else:
                raise RuntimeError(f"Service startup timeout: {log}")
            assert health["version"] == EXPECTED_VERSION and health["singleEngineVersion"] == "1.0.10"
            assert health["multiOutputModes"] == ["original", "cutout"]
            single_fit = json.loads(request("/align", encode_packet({"source": meta(single), "target": meta(single), "priority": "face", "mode": "auto"}, single.tobytes()*2)))
            assert single_fit["ok"] and single_fit["alignmentMethod"] == "face_mesh_weighted"
            scan = json.loads(request("/multi/detect", encode_packet({"source": meta(source), "target": meta(target), "personCount": 4}, source.tobytes()+target.tobytes())))
            assert len(scan["source"]["people"]) == 4 and len(scan["target"]["people"]) == 4
            pairs = [{"source": 5-i, "target": i} for i in range(1, 5)]
            fitted = json.loads(request("/multi/align", json.dumps({"session": scan["session"], "pairs": pairs,
                                                                  "strategy": "operator", "priority": "face", "mode": "auto"}).encode()))
            for result, pair in zip(fitted["results"], pairs):
                assert result["ok"], result
                assert result["source"] == pair["source"] and result["target"] == pair["target"]
                header = {"session": scan["session"], "job": result["job"], "source": meta(source),
                          "document": {"width": target.shape[1], "height": target.shape[0]}, "interpolation": "lanczos", "outputMode": "cutout"}
                output_header, payload = decode_packet(request("/multi/render", encode_packet(header, source.tobytes())))
                assert output_header["ok"] and output_header["byteLength"] == len(payload)
                assert output_header["outputMode"] == "cutout"
                alpha = np.frombuffer(payload, np.uint8)[3::4]
                assert np.any(alpha > 0) and np.any(alpha == 0)
            partial_scan = json.loads(request("/multi/detect", encode_packet({"source": meta(single), "target": meta(target), "personCount": 4}, single.tobytes()+target.tobytes())))
            assert len(partial_scan["source"]["people"]) == 1
            assert len(partial_scan["target"]["people"]) == 4
            partial = json.loads(request("/multi/align", json.dumps({"session": partial_scan["session"], "pairs": [{"source": 1, "target": 3}],
                                                                   "strategy": "operator", "priority": "face", "mode": "auto"}).encode()))
            assert len(partial["results"]) == 1 and partial["results"][0]["ok"], partial
            chosen = partial["results"][0]
            assert chosen["source"] == 1 and chosen["target"] == 3
            output_header, payload = decode_packet(request("/multi/render", encode_packet({"session": partial_scan["session"],
                "job": chosen["job"], "source": meta(single), "document": {"width": target.shape[1], "height": target.shape[0]}}, single.tobytes())))
            assert output_header["ok"] and output_header["byteLength"] == len(payload)
            assert output_header["outputMode"] == "original"
            missing_face_count = None
            if args.missing_faces_input:
                obscured = load(args.missing_faces_input)
                missing_scan = json.loads(request("/multi/detect", encode_packet({"source": meta(obscured),
                    "target": meta(obscured), "personCount": 2}, obscured.tobytes()*2)))
                assert missing_scan["ok"] and missing_scan["source"]["people"]
                missing_face_count = sum(not p["faceReady"] for p in missing_scan["source"]["people"])
                assert missing_face_count > 0
            print(json.dumps({"packaged": bool(args.exe), "version": health["version"], "singleMethod": single_fit["alignmentMethod"],
                              "detected": 4, "operatorReversedPairs": pairs, "rendered": len(fitted["results"]),
                              "partialPair": "1 source, 4 targets, only A1->B3 selected, 1 output",
                              "outputModes": "four explicit cutouts; one default original",
                              "detectedWithMissingFace": missing_face_count, "ok": True}))
        finally:
            proc.terminate()
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()
