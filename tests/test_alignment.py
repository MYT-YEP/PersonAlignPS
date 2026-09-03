from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

import cv2
import numpy as np


SERVICE_DIR = Path(__file__).resolve().parents[1] / "service"
sys.path.insert(0, str(SERVICE_DIR))

from alignment import (  # noqa: E402
    BODY_INDICES,
    FACE_INDICES,
    FACE_MESH_ANCHORS,
    PoseResult,
    _detect_pose_guided_face_mesh,
    align_people,
    estimate_from_points,
    transform_points,
    warp_rgba,
)


class SequenceEstimator:
    def __init__(self, results: list[PoseResult]) -> None:
        self.results = iter(results)

    def detect(self, rgba: np.ndarray) -> PoseResult:
        return next(self.results)


class AlignmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.points = np.array(
            [
                [10.0, 10.0],
                [30.0, 10.0],
                [8.0, 35.0],
                [32.0, 35.0],
                [12.0, 70.0],
                [28.0, 70.0],
                [10.0, 100.0],
                [30.0, 100.0],
            ]
        )

    def test_similarity_recovery(self) -> None:
        angle = math.radians(12.0)
        scale = 1.35
        matrix = np.array(
            [
                [scale * math.cos(angle), -scale * math.sin(angle), 80.0],
                [scale * math.sin(angle), scale * math.cos(angle), 25.0],
                [0.0, 0.0, 1.0],
            ]
        )
        target = transform_points(matrix, self.points)
        result = estimate_from_points(self.points, target, mode="similarity")
        recovered = np.array(result["matrix"])
        error = np.max(
            np.linalg.norm(transform_points(recovered, self.points) - target, axis=1)
        )
        self.assertLess(error, 1e-4)
        self.assertGreater(result["confidence"], 0.95)

    def test_pose_guided_face_crop_maps_mesh_back_to_raster(self) -> None:
        pose_points = np.zeros((33, 2), dtype=np.float64)
        pose_points[list(FACE_INDICES)] = np.array(
            [
                [150.0, 120.0],
                [143.0, 113.0],
                [140.0, 114.0],
                [136.0, 116.0],
                [157.0, 113.0],
                [160.0, 114.0],
                [164.0, 116.0],
                [132.0, 120.0],
                [168.0, 120.0],
                [143.0, 130.0],
                [157.0, 130.0],
            ]
        )
        landmarks = [
            SimpleNamespace(x=0.5, y=0.5)
            for _ in range(max(index for index, _ in FACE_MESH_ANCHORS) + 1)
        ]
        mesh = SimpleNamespace(
            process=lambda image: SimpleNamespace(
                multi_face_landmarks=[
                    SimpleNamespace(landmark=landmarks)
                ]
            )
        )

        points, weights, anchor_ids = _detect_pose_guided_face_mesh(
            mesh,
            np.zeros((300, 300, 3), dtype=np.uint8),
            pose_points,
        )

        self.assertIsNotNone(points)
        self.assertEqual(len(points), len(FACE_MESH_ANCHORS))
        self.assertEqual(len(weights), len(points))
        self.assertEqual(len(anchor_ids), len(points))
        expected_center = np.median(
            pose_points[list(FACE_INDICES)],
            axis=0,
        )
        self.assertLess(
            np.max(np.linalg.norm(points - expected_center, axis=1)),
            1e-6,
        )

    def test_auto_selects_affine_when_needed(self) -> None:
        matrix = np.array(
            [[1.55, 0.42, 50.0], [-0.18, 0.62, 40.0], [0.0, 0.0, 1.0]]
        )
        target = transform_points(matrix, self.points)
        result = estimate_from_points(self.points, target, mode="auto")
        self.assertEqual(result["model"], "affine")

    def test_warp_returns_tight_bounds(self) -> None:
        source = np.zeros((10, 20, 4), dtype=np.uint8)
        source[2:8, 3:17] = [200, 100, 50, 255]
        matrix = np.array(
            [[1.0, 0.0, 15.0], [0.0, 1.0, 20.0], [0.0, 0.0, 1.0]]
        )
        warped, bounds = warp_rgba(
            source,
            matrix,
            {"left": 0.0, "top": 0.0, "right": 20.0, "bottom": 10.0},
            {"width": 100, "height": 100},
            interpolation="nearest",
        )
        self.assertEqual(bounds["left"], 13)
        self.assertEqual(bounds["top"], 18)
        self.assertEqual(warped.shape[2], 4)

    def test_face_alignment_wins_when_body_pose_differs(self) -> None:
        source_points = np.zeros((33, 2), dtype=np.float64)
        source_points[list(FACE_INDICES)] = np.array(
            [
                [50, 45],
                [46, 40],
                [43, 40],
                [40, 41],
                [54, 40],
                [57, 40],
                [60, 41],
                [36, 44],
                [64, 44],
                [45, 52],
                [55, 52],
            ],
            dtype=np.float64,
        )
        body_only = [index for index in BODY_INDICES if index not in FACE_INDICES]
        source_points[body_only] = np.column_stack(
            [
                np.linspace(30.0, 70.0, len(body_only)),
                np.linspace(65.0, 180.0, len(body_only)),
            ]
        )
        angle = math.radians(8.0)
        face_matrix = np.array(
            [
                [1.2 * math.cos(angle), -1.2 * math.sin(angle), 35.0],
                [1.2 * math.sin(angle), 1.2 * math.cos(angle), 18.0],
                [0.0, 0.0, 1.0],
            ]
        )
        target_points = transform_points(face_matrix, source_points)
        target_points[body_only] += np.array([90.0, -35.0])
        visibility = np.ones(33, dtype=np.float64)
        empty = np.zeros((200, 200, 4), dtype=np.uint8)
        bounds = {"left": 0.0, "top": 0.0, "right": 200.0, "bottom": 200.0}
        estimator = SequenceEstimator(
            [
                PoseResult(source_points, visibility, None),
                PoseResult(target_points, visibility, None),
            ]
        )

        result = align_people(empty, empty, bounds, bounds, "auto", estimator)

        self.assertEqual(result["alignmentFocus"], "face")
        recovered = np.asarray(result["matrix"])
        face_error = np.max(
            np.linalg.norm(
                transform_points(recovered, source_points[list(FACE_INDICES)])
                - target_points[list(FACE_INDICES)],
                axis=1,
            )
        )
        self.assertLess(face_error, 1e-4)

    def test_dense_weighted_face_mesh_wins_over_pose_and_outliers(self) -> None:
        anchor_pairs = FACE_MESH_ANCHORS[:14]
        anchor_ids = [item[0] for item in anchor_pairs]
        weights = np.asarray([item[1] for item in anchor_pairs], dtype=np.float64)
        angles = np.linspace(0.0, math.tau, len(anchor_ids), endpoint=False)
        source_face = np.column_stack(
            [80.0 + np.cos(angles) * 28.0, 75.0 + np.sin(angles) * 38.0]
        )
        angle = math.radians(-6.0)
        matrix = np.array(
            [
                [1.12 * math.cos(angle), -1.12 * math.sin(angle), 24.0],
                [1.12 * math.sin(angle), 1.12 * math.cos(angle), 17.0],
                [0.0, 0.0, 1.0],
            ]
        )
        target_face = transform_points(matrix, source_face)
        target_face[-2:] += np.array([35.0, -24.0])

        source_pose_points = np.zeros((33, 2), dtype=np.float64)
        target_pose_points = np.zeros((33, 2), dtype=np.float64)
        source_pose_points[list(FACE_INDICES)] = source_face[: len(FACE_INDICES)]
        target_pose_points[list(FACE_INDICES)] = (
            source_pose_points[list(FACE_INDICES)] + np.array([120.0, 70.0])
        )
        visibility = np.ones(33, dtype=np.float64)
        empty = np.zeros((220, 220, 4), dtype=np.uint8)
        bounds = {"left": 0.0, "top": 0.0, "right": 220.0, "bottom": 220.0}
        estimator = SequenceEstimator(
            [
                PoseResult(
                    source_pose_points,
                    visibility,
                    None,
                    source_face,
                    weights,
                    anchor_ids,
                ),
                PoseResult(
                    target_pose_points,
                    visibility,
                    None,
                    target_face,
                    weights,
                    anchor_ids,
                ),
            ]
        )

        result = align_people(empty, empty, bounds, bounds, "auto", estimator)

        self.assertEqual(result["alignmentMethod"], "face_mesh_weighted")
        self.assertEqual(result["model"], "similarity")
        recovered = np.asarray(result["matrix"])
        stable_error = np.median(
            np.linalg.norm(
                transform_points(recovered, source_face[:-2]) - target_face[:-2],
                axis=1,
            )
        )
        self.assertLess(stable_error, 0.5)
        self.assertGreaterEqual(result["inlierPoints"], len(source_face) - 2)

    def test_body_fallback_when_face_is_not_visible(self) -> None:
        source_points = np.zeros((33, 2), dtype=np.float64)
        body_only = [index for index in BODY_INDICES if index not in FACE_INDICES]
        source_points[body_only] = np.column_stack(
            [
                np.linspace(30.0, 70.0, len(body_only)),
                np.linspace(65.0, 180.0, len(body_only)),
            ]
        )
        matrix = np.array(
            [[1.0, 0.0, 22.0], [0.0, 1.0, 14.0], [0.0, 0.0, 1.0]]
        )
        target_points = transform_points(matrix, source_points)
        visibility = np.ones(33, dtype=np.float64)
        visibility[list(FACE_INDICES)] = 0.0
        empty = np.zeros((200, 200, 4), dtype=np.uint8)
        bounds = {"left": 0.0, "top": 0.0, "right": 200.0, "bottom": 200.0}
        estimator = SequenceEstimator(
            [
                PoseResult(source_points, visibility, None),
                PoseResult(target_points, visibility, None),
            ]
        )

        result = align_people(
            empty,
            empty,
            bounds,
            bounds,
            "translation",
            estimator,
        )

        self.assertEqual(result["alignmentFocus"], "body")

    def test_silhouette_priority_refines_biased_face_translation(self) -> None:
        size = 240
        source_mask = np.zeros((size, size), dtype=np.float32)
        yy, xx = np.ogrid[:size, :size]
        source_mask[
            ((xx - 100.0) / 42.0) ** 2 + ((yy - 120.0) / 82.0) ** 2 <= 1.0
        ] = 1.0
        expected = np.array(
            [[1.0, 0.0, 18.0], [0.0, 1.0, 12.0], [0.0, 0.0, 1.0]]
        )
        target_mask = np.zeros_like(source_mask)
        target_mask[12:, 18:] = source_mask[:-12, :-18]
        # A connected extra shape emulates clothing/background absorbed by segmentation.
        target_mask[92:132, 52:77] = 1.0

        anchor_pairs = FACE_MESH_ANCHORS[:14]
        anchor_ids = [item[0] for item in anchor_pairs]
        weights = np.asarray([item[1] for item in anchor_pairs], dtype=np.float64)
        angles = np.linspace(0.0, math.tau, len(anchor_ids), endpoint=False)
        source_face = np.column_stack(
            [100.0 + np.cos(angles) * 18.0, 55.0 + np.sin(angles) * 24.0]
        )
        target_face = transform_points(expected, source_face) + [4.0, 0.0]
        source_points = np.tile([100.0, 120.0], (33, 1)).astype(np.float64)
        target_points = transform_points(expected, source_points)
        source_points[0] = [100.0, 55.0]
        target_points[0] = [118.0, 67.0]
        visibility = np.ones(33, dtype=np.float64)
        rgba = np.zeros((size, size, 4), dtype=np.uint8)
        bounds = {
            "left": 0.0,
            "top": 0.0,
            "right": float(size),
            "bottom": float(size),
        }
        estimator = SequenceEstimator(
            [
                PoseResult(
                    source_points,
                    visibility,
                    source_mask,
                    source_face,
                    weights,
                    anchor_ids,
                ),
                PoseResult(
                    target_points,
                    visibility,
                    target_mask,
                    target_face,
                    weights,
                    anchor_ids,
                ),
            ]
        )

        result = align_people(
            rgba,
            rgba,
            bounds,
            bounds,
            "auto",
            estimator,
            priority="silhouette",
        )

        self.assertEqual(result["priorityUsed"], "silhouette")
        self.assertEqual(result["alignmentFocus"], "silhouette")
        self.assertEqual(
            result["alignmentMethod"],
            "silhouette_face_constrained",
        )
        self.assertTrue(result["contourRefinementApplied"])
        recovered = np.asarray(result["matrix"])
        self.assertLess(np.linalg.norm(recovered[:2, 2] - [18.0, 12.0]), 1.5)
        self.assertGreater(result["contourImprovement"], 0.10)

    def test_silhouette_dense_texture_reaches_sub_two_pixel_error(self) -> None:
        size = 320
        rng = np.random.default_rng(42)
        source_mask = np.zeros((size, size), dtype=np.uint8)
        cv2.ellipse(source_mask, (150, 165), (78, 125), 0, 0, 360, 255, -1)
        texture = rng.integers(0, 256, (size, size, 3), dtype=np.uint8)
        source_rgba = np.zeros((size, size, 4), dtype=np.uint8)
        source_rgba[:, :, :3] = texture
        source_rgba[:, :, 3] = source_mask
        expected = np.array(
            [[1.0, 0.0, 13.4], [0.0, 1.0, 9.7], [0.0, 0.0, 1.0]]
        )
        target_rgba = cv2.warpAffine(
            source_rgba,
            expected[:2],
            (size, size),
            flags=cv2.INTER_LINEAR,
        )
        target_mask = cv2.warpAffine(
            source_mask,
            expected[:2],
            (size, size),
            flags=cv2.INTER_NEAREST,
        )
        points = np.column_stack(
            [np.linspace(120.0, 180.0, 33), np.linspace(55.0, 275.0, 33)]
        )
        target_points = transform_points(expected, points)
        visibility = np.ones(33, dtype=np.float64)
        bounds = {
            "left": 0.0,
            "top": 0.0,
            "right": float(size),
            "bottom": float(size),
        }
        estimator = SequenceEstimator(
            [
                PoseResult(points, visibility, source_mask / 255.0),
                PoseResult(target_points, visibility, target_mask / 255.0),
            ]
        )

        result = align_people(
            source_rgba,
            target_rgba,
            bounds,
            bounds,
            "auto",
            estimator,
            priority="silhouette",
        )

        self.assertEqual(result["alignmentMethod"], "silhouette_dense_texture")
        self.assertLess(result["denseMedianErrorPx"], 2.0)
        self.assertGreaterEqual(result["denseInlierCount"], 15)
        recovered = np.asarray(result["matrix"])
        self.assertLess(np.linalg.norm(recovered[:2, 2] - [13.4, 9.7]), 1.0)

    def test_silhouette_priority_requires_segmentation(self) -> None:
        points = np.tile([100.0, 100.0], (33, 1)).astype(np.float64)
        visibility = np.ones(33, dtype=np.float64)
        empty = np.zeros((220, 220, 4), dtype=np.uint8)
        bounds = {"left": 0.0, "top": 0.0, "right": 220.0, "bottom": 220.0}
        estimator = SequenceEstimator(
            [
                PoseResult(points, visibility, None),
                PoseResult(points, visibility, None),
            ]
        )

        with self.assertRaisesRegex(Exception, "人物分割不可用"):
            align_people(
                empty,
                empty,
                bounds,
                bounds,
                "auto",
                estimator,
                priority="silhouette",
            )

    def test_old_torso_priority_alias_uses_silhouette(self) -> None:
        mask = np.zeros((160, 160), dtype=np.float32)
        mask[30:140, 45:115] = 1.0
        points = np.column_stack(
            [np.linspace(60.0, 100.0, 33), np.linspace(35.0, 135.0, 33)]
        )
        target_points = points + [8.0, 6.0]
        visibility = np.ones(33, dtype=np.float64)
        rgba = np.zeros((160, 160, 4), dtype=np.uint8)
        target_mask = np.zeros_like(mask)
        target_mask[6:, 8:] = mask[:-6, :-8]
        bounds = {"left": 0.0, "top": 0.0, "right": 160.0, "bottom": 160.0}
        estimator = SequenceEstimator(
            [
                PoseResult(points, visibility, mask),
                PoseResult(target_points, visibility, target_mask),
            ]
        )

        result = align_people(
            rgba,
            rgba,
            bounds,
            bounds,
            "translation",
            estimator,
            priority="torso",
        )

        self.assertEqual(result["priorityUsed"], "silhouette")

    def test_unknown_priority_is_rejected(self) -> None:
        empty = np.zeros((20, 20, 4), dtype=np.uint8)
        bounds = {"left": 0.0, "top": 0.0, "right": 20.0, "bottom": 20.0}
        estimator = SequenceEstimator([])
        with self.assertRaisesRegex(Exception, "对齐优先级"):
            align_people(
                empty,
                empty,
                bounds,
                bounds,
                "auto",
                estimator,
                priority="unknown",
            )


if __name__ == "__main__":
    unittest.main()
