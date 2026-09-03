"""Real-model regression with covered faces; private fixtures stay local."""
import argparse
import json
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import MultiDetector, describe_people, AlignmentError
from server_multi import MODEL


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    image = cv2.cvtColor(cv2.imdecode(np.fromfile(args.image, np.uint8), cv2.IMREAD_UNCHANGED), cv2.COLOR_BGRA2RGBA)
    detector = MultiDetector(MODEL)
    try:
        original = detector.detect(image)
        assert len(original) == 2
        face_model = detector.face
        class BlankFaceCrop:
            def process(self, crop):
                # Real Face Mesh processes an empty crop while real Pose still
                # sees the original bodies: isolate the missing-face contract.
                return face_model.process(np.full_like(crop, 127))
        detector.face = BlankFaceCrop()
        try:
            missing_people = detector.detect(image)
            preview = describe_people(image, missing_people, "A")
            assert len(missing_people) == 2
            assert all(not p["faceReady"] for p in preview["people"])
            print(json.dumps({"case": "real_pose_with_empty_face_crops", "detectedPeople": 2, "avatars": 2, "ok": True}))
        finally:
            detector.face = face_model
        for hidden_count in (1, 2):
            hidden = image.copy()
            for person in original[:hidden_count]:
                face = person.pose.face_points
                assert face is not None
                center = (face.min(axis=0)+face.max(axis=0))/2
                radius = np.ptp(face, axis=0).max()
                left, top = np.maximum(0, np.floor(center-radius)).astype(int)
                right, bottom = np.minimum([image.shape[1], image.shape[0]], np.ceil(center+radius)).astype(int)
                hidden[top:bottom, left:right] = [127, 127, 127, 255]
            try:
                people = detector.detect(hidden)
            except AlignmentError as exc:
                print(json.dumps({"case": "fully_occluded_input", "hiddenFaces": hidden_count,
                                  "detectedPeople": 0, "modelLimitation": str(exc)}, ensure_ascii=False))
                continue
            preview = describe_people(hidden, people, "A")
            missing = sum(not p["faceReady"] for p in preview["people"])
            assert 1 <= len(people) <= 2
            assert all(p["thumbnail"].startswith("data:image/png;base64,") for p in preview["people"])
            cv2.imwrite(str(args.output/f"hidden-{hidden_count}.png"), cv2.cvtColor(hidden, cv2.COLOR_RGBA2BGRA))
            print(json.dumps({"case": "fully_occluded_input", "hiddenFaces": hidden_count, "detectedPeople": len(people), "faceUnavailable": missing,
                              "avatars": len(preview["people"]), "ok": True}))
    finally:
        detector.close()


if __name__ == "__main__":
    main()
