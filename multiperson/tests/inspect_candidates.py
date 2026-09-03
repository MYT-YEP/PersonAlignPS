"""Local diagnostics for overlapping multi-person detections."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
from smoke_photos import load, preview

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import MultiDetector
from server_multi import MODEL


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    rgba, _ = preview(load(args.image))
    height, width = rgba.shape[:2]
    detector = MultiDetector(MODEL)
    raw_pose = detector.pose
    captured = []
    def record(image):
        result = raw_pose.detect(image)
        captured.append(result)
        return result
    detector.pose = SimpleNamespace(detect=record)
    people = detector.detect(rgba)
    regions = [(0, 0, width, height)]
    if width >= height*.85:
        side = min(width, round(height*1.3))
        steps = max(2, int(np.ceil((width-side)/(side*.6)))+1)
        regions += [(round(x), 0, round(x)+side, height) for x in np.linspace(0, width-side, steps)]
    else:
        regions += [(0, round(height*y), width, min(height, round(height*(y+.66)))) for y in (0, .34)]
    masks = []
    rows = []
    for region, result in zip(regions, captured):
        left, top, right, bottom = region
        for points, segmented in zip(result.pose_landmarks, result.segmentation_masks or []):
            mask = np.zeros((height, width), bool)
            mask[top:bottom, left:right] = segmented.numpy_view() > .5
            masks.append(mask)
            rows.append({"region": region, "area": int(mask.sum()),
                         "points": [[round(p.x*(right-left)+left, 1), round(p.y*(bottom-top)+top, 1), round(min(p.presence,p.visibility), 3)] for p in points]})
    overlaps = [[round(np.count_nonzero(a & b)/max(1, min(a.sum(), b.sum())), 3) for b in masks] for a in masks]
    print(json.dumps({"candidates": rows, "containment": overlaps,
        "people": [{"id": p.id, "nose": p.pose.points[0].tolist(), "faceReady": p.pose.face_points is not None} for p in people]}, indent=2))
    raw_pose.close()
    detector.face.close()


if __name__ == "__main__":
    main()
