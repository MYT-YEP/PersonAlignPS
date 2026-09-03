"""Regression for the (None, None, None) result of the frozen face helper."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import MultiDetector, describe_people


def fake_detector():
    detector = MultiDetector.__new__(MultiDetector)
    detector.mp = SimpleNamespace(Image=lambda **kw: kw["data"], ImageFormat=SimpleNamespace(SRGB=1))
    landmarks = []
    masks = []
    for x in (.25, .75):
        pose = [SimpleNamespace(x=x, y=.3, visibility=1., presence=1.) for _ in range(33)]
        pose[7].x, pose[8].x = x-.04, x+.04
        pose[11].x, pose[12].x = x-.12, x+.12
        landmarks.append(pose)
        mask = np.zeros((128, 128), dtype=np.float32)
        mask[10:120, round(x*128)-24:round(x*128)+24] = 1
        masks.append(SimpleNamespace(numpy_view=lambda mask=mask: mask))
    result = SimpleNamespace(pose_landmarks=landmarks, segmentation_masks=masks)
    detector.pose = SimpleNamespace(detect=lambda _: result)
    detector.face = SimpleNamespace(process=lambda _: SimpleNamespace(multi_face_landmarks=None))
    return detector


class MissingFaceTests(unittest.TestCase):
    def setUp(self):
        self.detector = fake_detector()
        self.image = np.full((128, 128, 4), 255, np.uint8)

    def test_real_helper_empty_tuple_keeps_both_bodies(self):
        people = self.detector.detect(self.image)
        self.assertEqual(len(people), 2)
        self.assertTrue(all(person.pose.face_points is None for person in people))
        preview = describe_people(self.image, people, "A")
        self.assertEqual([p["faceReady"] for p in preview["people"]], [False, False])
        self.assertTrue(all(p["thumbnail"].startswith("data:image/png;base64,") for p in preview["people"]))

    def test_one_missing_face_does_not_drop_other_person(self):
        points = np.array([[94, 35], [96, 38], [98, 35]], dtype=np.float64)
        complete = (points, np.ones(3), [33, 1, 263])
        with patch("engine._detect_pose_guided_face_mesh", side_effect=[(None, None, None), complete]):
            people = self.detector.detect(self.image)
        self.assertEqual([p.id for p in people], [1, 2])
        self.assertIsNone(people[0].pose.face_points)
        np.testing.assert_array_equal(people[1].pose.face_points, points)

    def test_incomplete_anchor_metadata_is_not_iterated(self):
        points = np.array([[32., 38.], [30., 35.]])
        for incomplete in ((points, np.ones(2), None), (points, None, [1, 33]), (None, np.ones(2), [1, 33])):
            with self.subTest(incomplete=incomplete), patch("engine._detect_pose_guided_face_mesh", return_value=incomplete):
                people = self.detector.detect(self.image)
                self.assertEqual(len(people), 2)
                self.assertTrue(all(p.pose.face_points is None for p in people))


if __name__ == "__main__":
    unittest.main()
