"""Local-only known-transform regression; no photos are uploaded or packaged."""
import argparse
import json
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import MultiDetector, align_pair, render_person, describe_people
from server_multi import MODEL


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--people", type=int, choices=[2, 3, 4], default=2)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    raw = cv2.imdecode(np.fromfile(args.image, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    rgba = cv2.cvtColor(raw, cv2.COLOR_BGRA2RGBA if raw.shape[2] == 4 else cv2.COLOR_BGR2RGBA)
    scale = min(640, (2000-80*args.people)/args.people) / max(rgba.shape[:2])
    tile = cv2.resize(rgba, None, fx=scale, fy=scale)
    h, w = tile.shape[:2]
    canvas = np.full((h+160, (w+80)*args.people, 4), 255, np.uint8)
    for i in range(args.people):
        left = 40+(w+80)*i
        canvas[80:80+h, left:left+w] = tile
    angle = 3.0
    matrix = np.vstack([cv2.getRotationMatrix2D((canvas.shape[1]/2, canvas.shape[0]/2), angle, .93), [0, 0, 1]])
    matrix[:2, 2] += [12, -6]
    target = cv2.warpPerspective(canvas, matrix, (canvas.shape[1], canvas.shape[0]), borderValue=(255,255,255,255))
    bounds = {"left": 0, "top": 0, "right": canvas.shape[1], "bottom": canvas.shape[0]}
    detector = MultiDetector(MODEL)
    try:
        source_people, target_people = detector.detect(canvas), detector.detect(target)
        report = {"sourceCount": len(source_people), "targetCount": len(target_people), "results": []}
        (args.output / "avatars.json").write_text(json.dumps({"source": describe_people(canvas, source_people, "A"),
                                                            "target": describe_people(target, target_people, "B")}), encoding="utf-8")
        if len(source_people) != args.people or len(target_people) != args.people:
            raise AssertionError(f"Multi-person detection failed: {report}")
        for index, (a, b) in enumerate(zip(source_people, target_people), 1):
            for priority in ("face", "silhouette"):
                fit = align_pair(canvas, target, bounds, bounds, a, b, priority)
                anchors = a.pose.face_points if priority == "face" else a.pose.points[[11,12,23,24]]
                def apply(m):
                    return cv2.perspectiveTransform(anchors[None].astype(np.float64), np.asarray(m))[0]
                known_error = np.linalg.norm(apply(fit["matrix"])-apply(matrix), axis=1)
                report["results"].append({"pair": index, "priority": priority,
                                          "knownTransformMedianPx": float(np.median(known_error)),
                                          "reportedMedianPx": fit.get("weightedMedianErrorPx", fit["medianErrorPx"]),
                                          "method": fit["alignmentMethod"]})
                rendered, output_bounds = render_person(canvas, bounds, a.pose.mask, fit["matrix"],
                                                         {"width": canvas.shape[1], "height": canvas.shape[0]})
                cv2.imwrite(str(args.output / f"person-{index}-{priority}.png"), cv2.cvtColor(rendered, cv2.COLOR_RGBA2BGRA))
                if float(np.median(known_error)) > 3:
                    raise AssertionError(f"Known-transform regression exceeded 3px: {report['results'][-1]}")
        # Same selected source to both targets is a different transform per target.
        for b in target_people:
            fit = align_pair(canvas, target, bounds, bounds, source_people[0], b, "face")
            report["results"].append({"oneToManyTarget": b.id, "method": fit["alignmentMethod"], "matrix": fit["matrix"]})
        cv2.imwrite(str(args.output / "source.png"), cv2.cvtColor(canvas, cv2.COLOR_RGBA2BGRA))
        cv2.imwrite(str(args.output / "target.png"), cv2.cvtColor(target, cv2.COLOR_RGBA2BGRA))
        (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        detector.close()


if __name__ == "__main__":
    main()
