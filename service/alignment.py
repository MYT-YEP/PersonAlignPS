"""Pose-guided person registration and geometric image warping."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import cv2
import numpy as np


FACE_INDICES = tuple(range(11))

# Stable Face Mesh anchors. Eyes and the nose carry most of the fit; mouth and
# contour points only help RANSAC reject a geometrically inconsistent match.
FACE_MESH_ANCHORS = (
    (33, 1.20),
    (133, 1.30),
    (159, 0.80),
    (145, 0.80),
    (263, 1.20),
    (362, 1.30),
    (386, 0.80),
    (374, 0.80),
    (468, 1.45),
    (473, 1.45),
    (168, 1.20),
    (6, 1.15),
    (1, 1.35),
    (2, 1.00),
    (98, 0.65),
    (327, 0.65),
    (61, 0.45),
    (291, 0.45),
    (10, 0.35),
    (152, 0.25),
)

BODY_INDICES = (
    0,   # nose
    2, 5,  # eyes
    7, 8,  # ears
    11, 12,  # shoulders
    13, 14,  # elbows
    15, 16,  # wrists
    23, 24,  # hips
    25, 26,  # knees
    27, 28,  # ankles
    29, 30,  # heels
    31, 32,  # feet
)

PRIORITY_LABELS = {
    "smart": "智能",
    "face": "面部",
    "silhouette": "整体轮廓",
    "full_body": "全身",
}

MODEL_LABELS = {
    "translation": "平移",
    "similarity": "相似变换",
    "affine": "仿射变换",
    "perspective": "透视变换",
}


class AlignmentError(RuntimeError):
    pass


@dataclass
class PoseResult:
    points: np.ndarray
    visibility: np.ndarray
    mask: np.ndarray | None
    face_points: np.ndarray | None = None
    face_weights: np.ndarray | None = None
    face_anchor_ids: list[int] | None = None
    face_detection: str | None = None


class MediaPipePoseEstimator:
    """Lazy MediaPipe wrapper so the server can report setup errors cleanly."""

    def __init__(self) -> None:
        try:
            import mediapipe as mp
        except ImportError as exc:
            raise AlignmentError(
                "MediaPipe 未安装，请先运行“安装环境.cmd”。"
            ) from exc

        if not hasattr(mp, "solutions"):
            raise AlignmentError(
                "当前 MediaPipe 版本不包含 solutions API，请按 requirements.txt "
                "安装 0.10.21。"
            )

        self._pose = mp.solutions.pose.Pose(
            static_image_mode=True,
            model_complexity=2,
            enable_segmentation=True,
            smooth_landmarks=False,
            min_detection_confidence=0.35,
        )
        self._face_mesh = mp.solutions.face_mesh.FaceMesh(
            static_image_mode=True,
            max_num_faces=5,
            refine_landmarks=True,
            min_detection_confidence=0.35,
        )

    def close(self) -> None:
        self._pose.close()
        self._face_mesh.close()

    def detect(self, rgba: np.ndarray) -> PoseResult:
        rgb = _composite_rgba_for_detection(rgba)
        result = self._pose.process(rgb)
        if not result.pose_landmarks:
            raise AlignmentError("未检测到完整人物，请确认所选图层包含清晰可见的人物。")

        landmarks = result.pose_landmarks.landmark
        points = np.array(
            [[item.x * rgba.shape[1], item.y * rgba.shape[0]] for item in landmarks],
            dtype=np.float64,
        )
        visibility = np.array(
            [float(getattr(item, "visibility", 1.0)) for item in landmarks],
            dtype=np.float64,
        )
        mask = None
        if result.segmentation_mask is not None:
            mask = np.asarray(result.segmentation_mask, dtype=np.float32)
        face_points, face_weights, face_anchor_ids = _detect_pose_guided_face_mesh(
            self._face_mesh,
            rgb,
            points,
        )
        face_detection = "pose_guided_crop"
        if face_points is None:
            face_result = self._face_mesh.process(rgb)
            face_points, face_weights, face_anchor_ids = _select_face_mesh(
                face_result,
                points[0],
                rgba.shape[1],
                rgba.shape[0],
            )
            face_detection = "full_frame" if face_points is not None else None
        return PoseResult(
            points=points,
            visibility=visibility,
            mask=mask,
            face_points=face_points,
            face_weights=face_weights,
            face_anchor_ids=face_anchor_ids,
            face_detection=face_detection,
        )


def _select_face_mesh(
    result: Any,
    pose_nose: np.ndarray,
    width: int,
    height: int,
) -> tuple[np.ndarray | None, np.ndarray | None, list[int] | None]:
    faces = getattr(result, "multi_face_landmarks", None)
    if not faces:
        return None, None, None

    candidates: list[tuple[float, np.ndarray, np.ndarray, list[int]]] = []
    for face in faces:
        landmarks = face.landmark
        anchor_points: list[list[float]] = []
        anchor_weights: list[float] = []
        anchor_ids: list[int] = []
        for index, weight in FACE_MESH_ANCHORS:
            if index >= len(landmarks):
                continue
            item = landmarks[index]
            point = [float(item.x) * width, float(item.y) * height]
            if not np.all(np.isfinite(point)):
                continue
            anchor_points.append(point)
            anchor_weights.append(weight)
            anchor_ids.append(index)
        if len(anchor_points) < 8:
            continue
        points = np.asarray(anchor_points, dtype=np.float64)
        distance = float(np.linalg.norm(np.median(points, axis=0) - pose_nose))
        candidates.append(
            (
                distance,
                points,
                np.asarray(anchor_weights, dtype=np.float64),
                anchor_ids,
            )
        )

    if not candidates:
        return None, None, None
    _, points, weights, anchor_ids = min(candidates, key=lambda item: item[0])
    return points, weights, anchor_ids


def _detect_pose_guided_face_mesh(
    face_mesh: Any,
    rgb: np.ndarray,
    pose_points: np.ndarray,
) -> tuple[np.ndarray | None, np.ndarray | None, list[int] | None]:
    face_pose_points = pose_points[list(FACE_INDICES)]
    face_pose_points = face_pose_points[
        np.all(np.isfinite(face_pose_points), axis=1)
    ]
    if len(face_pose_points) < 3:
        return None, None, None

    center = np.median(face_pose_points, axis=0)
    span = max(
        float(np.ptp(face_pose_points[:, 0])),
        float(np.ptp(face_pose_points[:, 1])),
        24.0,
    )
    crop_side = max(96, int(math.ceil(span * 3.2)))
    crop_left = float(center[0] - crop_side * 0.5)
    crop_top = float(center[1] - crop_side * 0.5)
    crop_matrix = np.array(
        [[1.0, 0.0, -crop_left], [0.0, 1.0, -crop_top]],
        dtype=np.float32,
    )
    crop = cv2.warpAffine(
        rgb,
        crop_matrix,
        (crop_side, crop_side),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(127, 127, 127),
    )
    analysis_size = 512
    crop = cv2.resize(
        crop,
        (analysis_size, analysis_size),
        interpolation=cv2.INTER_CUBIC,
    )
    crop_scale = analysis_size / crop_side
    crop_nose = (pose_points[0] - [crop_left, crop_top]) * crop_scale
    result = face_mesh.process(crop)
    points, weights, anchor_ids = _select_face_mesh(
        result,
        crop_nose,
        analysis_size,
        analysis_size,
    )
    if points is None:
        return None, None, None

    points[:, 0] = crop_left + points[:, 0] / crop_scale
    points[:, 1] = crop_top + points[:, 1] / crop_scale
    return points, weights, anchor_ids


def _composite_rgba_for_detection(rgba: np.ndarray) -> np.ndarray:
    rgb = rgba[:, :, :3].astype(np.float32)
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    # Mid-gray avoids losing white clothing on white or dark clothing on black.
    composed = rgb * alpha + 127.0 * (1.0 - alpha)
    return np.clip(composed, 0, 255).astype(np.uint8)


def map_pose_to_document(
    pose: PoseResult,
    raster_width: int,
    raster_height: int,
    bounds: dict[str, float],
) -> PoseResult:
    scale_x = (float(bounds["right"]) - float(bounds["left"])) / raster_width
    scale_y = (float(bounds["bottom"]) - float(bounds["top"])) / raster_height
    mapped = pose.points.copy()
    mapped[:, 0] = float(bounds["left"]) + mapped[:, 0] * scale_x
    mapped[:, 1] = float(bounds["top"]) + mapped[:, 1] * scale_y
    mapped_face = None
    if pose.face_points is not None:
        mapped_face = pose.face_points.copy()
        mapped_face[:, 0] = float(bounds["left"]) + mapped_face[:, 0] * scale_x
        mapped_face[:, 1] = float(bounds["top"]) + mapped_face[:, 1] * scale_y
    return PoseResult(
        mapped,
        pose.visibility.copy(),
        pose.mask,
        mapped_face,
        None if pose.face_weights is None else pose.face_weights.copy(),
        None if pose.face_anchor_ids is None else list(pose.face_anchor_ids),
        pose.face_detection,
    )


def _translation_matrix(src: np.ndarray, dst: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    offsets = dst - src
    delta = np.median(offsets, axis=0)
    matrix = np.array(
        [[1.0, 0.0, delta[0]], [0.0, 1.0, delta[1]], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    return matrix, np.ones(len(src), dtype=bool)


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    order = np.argsort(values)
    ordered_values = values[order]
    ordered_weights = weights[order]
    cutoff = float(np.sum(ordered_weights)) * 0.5
    index = int(np.searchsorted(np.cumsum(ordered_weights), cutoff, side="left"))
    return float(ordered_values[min(index, len(ordered_values) - 1)])


def _weighted_translation_matrix(
    src: np.ndarray,
    dst: np.ndarray,
    weights: np.ndarray,
) -> np.ndarray:
    offsets = dst - src
    delta = np.array(
        [
            _weighted_median(offsets[:, 0], weights),
            _weighted_median(offsets[:, 1], weights),
        ],
        dtype=np.float64,
    )
    return np.array(
        [[1.0, 0.0, delta[0]], [0.0, 1.0, delta[1]], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )


def _fit_weighted_similarity(
    src: np.ndarray,
    dst: np.ndarray,
    weights: np.ndarray,
) -> np.ndarray:
    count = len(src)
    design = np.zeros((count * 2, 4), dtype=np.float64)
    values = np.zeros(count * 2, dtype=np.float64)
    design[0::2, 0] = src[:, 0]
    design[0::2, 1] = -src[:, 1]
    design[0::2, 2] = 1.0
    design[1::2, 0] = src[:, 1]
    design[1::2, 1] = src[:, 0]
    design[1::2, 3] = 1.0
    values[0::2] = dst[:, 0]
    values[1::2] = dst[:, 1]
    row_weights = np.repeat(np.sqrt(np.maximum(weights, 1e-8)), 2)
    parameters, *_ = np.linalg.lstsq(
        design * row_weights[:, None],
        values * row_weights,
        rcond=None,
    )
    a, b, tx, ty = parameters
    return np.array(
        [[a, -b, tx], [b, a, ty], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )


def _refine_weighted_model(
    matrix: np.ndarray,
    model: str,
    src: np.ndarray,
    dst: np.ndarray,
    weights: np.ndarray,
    threshold: float,
    initial_inliers: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    base_weights = np.maximum(np.asarray(weights, dtype=np.float64), 1e-6)
    base_weights /= float(np.max(base_weights))
    robust_weights = base_weights * np.where(initial_inliers, 1.0, 0.08)
    refined = matrix

    for _ in range(5):
        if np.count_nonzero(robust_weights > 1e-4) < 2:
            break
        if model == "translation":
            refined = _weighted_translation_matrix(src, dst, robust_weights)
        elif model == "similarity":
            refined = _fit_weighted_similarity(src, dst, robust_weights)
        else:
            break
        residuals = np.linalg.norm(transform_points(refined, src) - dst, axis=1)
        median = _weighted_median(residuals, base_weights)
        scale = max(threshold * 0.45, median * 1.4826, 0.35)
        cutoff = max(threshold, scale * 2.8)
        ratio = residuals / cutoff
        tukey = np.square(np.maximum(0.0, 1.0 - np.square(ratio)))
        robust_weights = base_weights * tukey

    residuals = np.linalg.norm(transform_points(refined, src) - dst, axis=1)
    median = _weighted_median(residuals, base_weights)
    inlier_limit = max(threshold, median * 2.8, 0.75)
    inliers = residuals <= inlier_limit
    return refined, inliers


def _as_homography(affine: np.ndarray | None) -> np.ndarray | None:
    if affine is None:
        return None
    return np.vstack([affine, [0.0, 0.0, 1.0]]).astype(np.float64)


def _estimate_model(
    model: str,
    src: np.ndarray,
    dst: np.ndarray,
    threshold: float,
) -> tuple[np.ndarray | None, np.ndarray]:
    if model == "translation":
        return _translation_matrix(src, dst)
    if model == "similarity":
        affine, inliers = cv2.estimateAffinePartial2D(
            src,
            dst,
            method=cv2.RANSAC,
            ransacReprojThreshold=threshold,
            maxIters=4000,
            confidence=0.995,
            refineIters=20,
        )
        return _as_homography(affine), _inlier_vector(inliers, len(src))
    if model == "affine":
        affine, inliers = cv2.estimateAffine2D(
            src,
            dst,
            method=cv2.RANSAC,
            ransacReprojThreshold=threshold,
            maxIters=4000,
            confidence=0.995,
            refineIters=20,
        )
        return _as_homography(affine), _inlier_vector(inliers, len(src))
    if model == "perspective":
        matrix, inliers = cv2.findHomography(
            src,
            dst,
            method=cv2.RANSAC,
            ransacReprojThreshold=threshold,
            maxIters=5000,
            confidence=0.995,
        )
        return matrix, _inlier_vector(inliers, len(src))
    raise AlignmentError(f"未知变换模式：{model}")


def _inlier_vector(inliers: np.ndarray | None, count: int) -> np.ndarray:
    if inliers is None:
        return np.zeros(count, dtype=bool)
    return np.asarray(inliers).reshape(-1).astype(bool)


def transform_points(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    homogeneous = np.column_stack([points, np.ones(len(points), dtype=np.float64)])
    projected = (matrix @ homogeneous.T).T
    denominator = projected[:, 2:3]
    if np.any(np.abs(denominator) < 1e-8):
        raise AlignmentError("透视变换出现无效坐标。")
    return projected[:, :2] / denominator


def _model_metrics(
    matrix: np.ndarray,
    src: np.ndarray,
    dst: np.ndarray,
    inliers: np.ndarray,
    body_diagonal: float,
    weights: np.ndarray | None = None,
) -> dict[str, float]:
    errors = np.linalg.norm(transform_points(matrix, src) - dst, axis=1)
    inlier_errors = errors[inliers] if np.any(inliers) else errors
    median_error = float(np.median(errors))
    mean_error = float(np.mean(errors))
    if weights is None:
        weighted_median_error = median_error
        weighted_inlier_ratio = float(np.mean(inliers))
    else:
        metric_weights = np.maximum(np.asarray(weights, dtype=np.float64), 1e-8)
        weighted_median_error = _weighted_median(errors, metric_weights)
        weighted_inlier_ratio = float(
            np.sum(metric_weights[inliers]) / np.sum(metric_weights)
        )
    return {
        "medianErrorPx": median_error,
        "weightedMedianErrorPx": weighted_median_error,
        "meanErrorPx": mean_error,
        "inlierMedianErrorPx": float(np.median(inlier_errors)),
        "normalizedError": weighted_median_error / max(body_diagonal, 1.0),
        "inlierRatio": float(np.mean(inliers)),
        "weightedInlierRatio": weighted_inlier_ratio,
    }


def _validate_matrix(matrix: np.ndarray, model: str) -> None:
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise AlignmentError("无法得到稳定的变换矩阵。")
    determinant = float(np.linalg.det(matrix[:2, :2]))
    if abs(determinant) < 1e-6:
        raise AlignmentError("变换矩阵接近奇异，无法安全应用。")
    if model in ("similarity", "affine"):
        singular_values = np.linalg.svd(matrix[:2, :2], compute_uv=False)
        if singular_values.min() < 0.05 or singular_values.max() > 20.0:
            raise AlignmentError("检测到异常缩放比例，请检查人物图层。")


def estimate_from_points(
    src: np.ndarray,
    dst: np.ndarray,
    mode: str = "auto",
    visibility: np.ndarray | None = None,
    weights: np.ndarray | None = None,
) -> dict[str, Any]:
    src = np.asarray(src, dtype=np.float64)
    dst = np.asarray(dst, dtype=np.float64)
    if src.shape != dst.shape or src.ndim != 2 or src.shape[1] != 2:
        raise AlignmentError("关键点数据格式不正确。")
    if len(src) < 2:
        raise AlignmentError("可用人体关键点不足。")

    fit_weights = None
    if weights is not None:
        fit_weights = np.asarray(weights, dtype=np.float64)
        if fit_weights.shape != (len(src),) or not np.all(np.isfinite(fit_weights)):
            raise AlignmentError("面部关键点权重格式无效。")
        fit_weights = np.maximum(fit_weights, 1e-6)

    body_extent = np.ptp(dst, axis=0)
    body_diagonal = float(np.linalg.norm(body_extent))
    threshold = max(2.0, body_diagonal * 0.025)
    minimum_points = {
        "translation": 2,
        "similarity": 3,
        "affine": 4,
        "perspective": 6,
    }
    requested_models = (
        ("similarity", "affine", "perspective")
        if mode == "auto"
        else (mode,)
    )

    candidates: dict[str, dict[str, Any]] = {}
    for model in requested_models:
        if model not in minimum_points:
            raise AlignmentError(f"未知变换模式：{mode}")
        if len(src) < minimum_points[model]:
            continue
        matrix, inliers = _estimate_model(model, src, dst, threshold)
        if matrix is None:
            continue
        try:
            if fit_weights is not None and model in ("translation", "similarity"):
                matrix, inliers = _refine_weighted_model(
                    matrix,
                    model,
                    src,
                    dst,
                    fit_weights,
                    threshold,
                    inliers,
                )
            _validate_matrix(matrix, model)
            metrics = _model_metrics(
                matrix,
                src,
                dst,
                inliers,
                body_diagonal,
                fit_weights,
            )
        except AlignmentError:
            continue
        candidates[model] = {
            "model": model,
            "matrix": matrix,
            "inliers": inliers,
            "metrics": metrics,
        }

    if not candidates:
        raise AlignmentError("关键点无法形成稳定的变换，请尝试手动模式或更清晰的图层。")

    if mode != "auto":
        chosen = candidates[mode]
    else:
        chosen = candidates.get("similarity")
        if chosen is None:
            chosen = next(iter(candidates.values()))
        similarity_error = chosen["metrics"]["normalizedError"]
        affine = candidates.get("affine")
        if (
            affine
            and similarity_error > 0.03
            and affine["metrics"]["normalizedError"] < similarity_error * 0.70
            and affine["metrics"]["inlierRatio"] >= 0.55
        ):
            chosen = affine
        perspective = candidates.get("perspective")
        if (
            perspective
            and chosen["metrics"]["normalizedError"] > 0.04
            and perspective["metrics"]["normalizedError"]
            < chosen["metrics"]["normalizedError"] * 0.65
            and perspective["metrics"]["inlierRatio"] >= 0.60
        ):
            chosen = perspective

    metrics = chosen["metrics"]
    mean_visibility = (
        float(np.mean(visibility)) if visibility is not None and len(visibility) else 1.0
    )
    confidence = (
        0.45 * metrics["weightedInlierRatio"]
        + 0.35 * max(0.0, 1.0 - metrics["normalizedError"] / 0.08)
        + 0.20 * mean_visibility
    )
    confidence = float(np.clip(confidence, 0.0, 1.0))

    return {
        "model": chosen["model"],
        "modelLabel": MODEL_LABELS[chosen["model"]],
        "matrix": chosen["matrix"].tolist(),
        "confidence": confidence,
        "matchedPoints": int(len(src)),
        "inlierPoints": int(np.sum(chosen["inliers"])),
        **metrics,
    }


def _raster_to_document_matrix(
    bounds: dict[str, float],
    width: int,
    height: int,
) -> np.ndarray:
    scale_x = (float(bounds["right"]) - float(bounds["left"])) / width
    scale_y = (float(bounds["bottom"]) - float(bounds["top"])) / height
    return np.array(
        [
            [scale_x, 0.0, float(bounds["left"])],
            [0.0, scale_y, float(bounds["top"])],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def _face_edge_image(image: np.ndarray) -> np.ndarray:
    if image.ndim == 3:
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    else:
        gray = image
    gray = cv2.GaussianBlur(gray.astype(np.float32), (5, 5), 0.9)
    gradient_x = cv2.Scharr(gray, cv2.CV_32F, 1, 0)
    gradient_y = cv2.Scharr(gray, cv2.CV_32F, 0, 1)
    magnitude = cv2.magnitude(gradient_x, gradient_y)
    scale = float(np.percentile(magnitude, 95))
    if scale > 1e-6:
        magnitude = np.clip(magnitude / scale, 0.0, 1.0)
    return magnitude.astype(np.float32)


def _try_refine_face_translation(
    source_rgba: np.ndarray,
    target_rgba: np.ndarray,
    source_bounds: dict[str, float],
    target_bounds: dict[str, float],
    source_face: np.ndarray,
    target_face: np.ndarray,
    weights: np.ndarray,
    matrix: np.ndarray,
) -> tuple[np.ndarray, dict[str, Any]]:
    metadata: dict[str, Any] = {
        "refinementApplied": False,
        "refinementResponse": 0.0,
        "refinementShiftPx": [0.0, 0.0],
    }
    try:
        source_to_document = _raster_to_document_matrix(
            source_bounds,
            source_rgba.shape[1],
            source_rgba.shape[0],
        )
        target_to_document = _raster_to_document_matrix(
            target_bounds,
            target_rgba.shape[1],
            target_rgba.shape[0],
        )
        document_to_target = np.linalg.inv(target_to_document)
        target_face_raster = transform_points(document_to_target, target_face)
        extent = np.ptp(target_face_raster, axis=0)
        face_diagonal = float(np.linalg.norm(extent))
        if face_diagonal < 28.0:
            return matrix, metadata

        padding = np.maximum(extent * np.array([0.55, 0.65]), [14.0, 16.0])
        minimum = np.floor(np.min(target_face_raster, axis=0) - padding).astype(int)
        maximum = np.ceil(np.max(target_face_raster, axis=0) + padding).astype(int)
        minimum = np.maximum(minimum, [0, 0])
        maximum = np.minimum(
            maximum,
            [target_rgba.shape[1], target_rgba.shape[0]],
        )
        crop_width, crop_height = (maximum - minimum).tolist()
        if crop_width < 48 or crop_height < 48:
            return matrix, metadata

        document_to_crop = np.array(
            [
                [1.0, 0.0, -float(minimum[0])],
                [0.0, 1.0, -float(minimum[1])],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
        source_to_crop = (
            document_to_crop
            @ document_to_target
            @ matrix
            @ source_to_document
        )
        source_rgb = _composite_rgba_for_detection(source_rgba)
        source_gray = cv2.cvtColor(source_rgb, cv2.COLOR_RGB2GRAY)
        warped_source = cv2.warpPerspective(
            source_gray,
            source_to_crop,
            (crop_width, crop_height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=127,
        )
        warped_alpha = cv2.warpPerspective(
            source_rgba[:, :, 3],
            source_to_crop,
            (crop_width, crop_height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        target_rgb = _composite_rgba_for_detection(target_rgba)
        target_crop = target_rgb[
            minimum[1] : maximum[1],
            minimum[0] : maximum[0],
        ]

        local_face = target_face_raster - minimum
        hull = cv2.convexHull(np.round(local_face).astype(np.int32))
        face_mask = np.zeros((crop_height, crop_width), dtype=np.uint8)
        cv2.fillConvexPoly(face_mask, hull, 255)
        dilation = max(5, int(round(face_diagonal * 0.16)))
        if dilation % 2 == 0:
            dilation += 1
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE,
            (dilation, dilation),
        )
        face_mask = cv2.dilate(face_mask, kernel)
        face_mask = np.minimum(face_mask, (warped_alpha > 32).astype(np.uint8) * 255)
        if np.count_nonzero(face_mask) < 600:
            return matrix, metadata

        source_edges = _face_edge_image(warped_source)
        target_edges = _face_edge_image(target_crop)
        window = cv2.createHanningWindow(
            (crop_width, crop_height),
            cv2.CV_32F,
        )
        weight_mask = face_mask.astype(np.float32) / 255.0
        source_signal = source_edges * weight_mask * window
        target_signal = target_edges * weight_mask * window
        if float(np.std(source_signal)) < 0.01 or float(np.std(target_signal)) < 0.01:
            return matrix, metadata

        shift, response = cv2.phaseCorrelate(source_signal, target_signal)
        shift_array = np.asarray(shift, dtype=np.float64)
        if not np.all(np.isfinite(shift_array)) or not math.isfinite(response):
            return matrix, metadata
        metadata["refinementResponse"] = float(response)
        metadata["refinementShiftPx"] = shift_array.round(3).tolist()

        maximum_shift = min(8.0, max(1.25, face_diagonal * 0.045))
        if float(response) < 0.12 or float(np.linalg.norm(shift_array)) > maximum_shift:
            return matrix, metadata

        document_shift = target_to_document[:2, :2] @ shift_array
        correction = np.array(
            [
                [1.0, 0.0, document_shift[0]],
                [0.0, 1.0, document_shift[1]],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
        candidate = correction @ matrix
        before_errors = np.linalg.norm(
            transform_points(matrix, source_face) - target_face,
            axis=1,
        )
        after_errors = np.linalg.norm(
            transform_points(candidate, source_face) - target_face,
            axis=1,
        )
        before = _weighted_median(before_errors, weights)
        after = _weighted_median(after_errors, weights)
        document_pixel = float(np.mean(np.diag(target_to_document)[:2]))
        allowance = max(0.45 * document_pixel, before * 0.18)
        if after > before + allowance:
            return matrix, metadata

        metadata["refinementApplied"] = True
        return candidate, metadata
    except (cv2.error, np.linalg.LinAlgError, ValueError):
        return matrix, metadata


def _primary_person_mask(
    pose: PoseResult,
    raster_shape: tuple[int, ...],
    bounds: dict[str, float],
) -> np.ndarray:
    if pose.mask is None or pose.mask.ndim != 2:
        raise AlignmentError("人物分割不可用，无法进行整体轮廓对齐。")

    binary = (pose.mask >= 0.45).astype(np.uint8)
    if np.count_nonzero(binary) < max(100, int(binary.size * 0.001)):
        raise AlignmentError("人物轮廓面积过小，无法稳定进行整体轮廓对齐。")

    kernel_size = int(np.clip(round(max(binary.shape) / 160.0), 3, 9))
    if kernel_size % 2 == 0:
        kernel_size += 1
    kernel = np.ones((kernel_size, kernel_size), dtype=np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)

    component_count, labels, stats, centroids = cv2.connectedComponentsWithStats(
        binary,
        connectivity=8,
    )
    if component_count <= 1:
        raise AlignmentError("未提取到有效人物轮廓。")

    raster_height, raster_width = raster_shape[:2]
    bounds_width = float(bounds["right"]) - float(bounds["left"])
    bounds_height = float(bounds["bottom"]) - float(bounds["top"])
    if bounds_width <= 0.0 or bounds_height <= 0.0:
        raise AlignmentError("人物图层边界无效。")
    nose_x = (
        (pose.points[0, 0] - float(bounds["left"]))
        / bounds_width
        * raster_width
    )
    nose_y = (
        (pose.points[0, 1] - float(bounds["top"]))
        / bounds_height
        * raster_height
    )
    pixel_x = int(np.clip(round(nose_x), 0, binary.shape[1] - 1))
    pixel_y = int(np.clip(round(nose_y), 0, binary.shape[0] - 1))
    component = int(labels[pixel_y, pixel_x])
    if component == 0:
        minimum_area = max(100, int(binary.size * 0.001))
        candidates = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] >= minimum_area) + 1
        if not len(candidates):
            component = int(np.argmax(stats[1:, cv2.CC_STAT_AREA]) + 1)
        else:
            distances = np.linalg.norm(
                centroids[candidates] - np.array([nose_x, nose_y]),
                axis=1,
            )
            component = int(candidates[int(np.argmin(distances))])

    return (labels == component).astype(np.uint8)


def _primary_person_contour(
    pose: PoseResult,
    raster_shape: tuple[int, ...],
    bounds: dict[str, float],
    maximum_points: int = 600,
) -> np.ndarray:
    component_mask = _primary_person_mask(pose, raster_shape, bounds)
    contours, _ = cv2.findContours(
        component_mask,
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_NONE,
    )
    if not contours:
        raise AlignmentError("未提取到有效人物轮廓边界。")
    contour = max(contours, key=cv2.contourArea)[:, 0, :].astype(np.float64)
    if len(contour) < 20:
        raise AlignmentError("人物轮廓边界点不足，无法稳定对齐。")
    if len(contour) > maximum_points:
        sample_indices = np.linspace(
            0,
            len(contour) - 1,
            maximum_points,
        ).astype(int)
        contour = contour[sample_indices]

    bounds_width = float(bounds["right"]) - float(bounds["left"])
    bounds_height = float(bounds["bottom"]) - float(bounds["top"])
    contour[:, 0] = (
        float(bounds["left"])
        + contour[:, 0] / component_mask.shape[1] * bounds_width
    )
    contour[:, 1] = (
        float(bounds["top"])
        + contour[:, 1] / component_mask.shape[0] * bounds_height
    )
    return contour


def _raster_points_to_document(
    points: np.ndarray,
    raster_shape: tuple[int, ...],
    bounds: dict[str, float],
) -> np.ndarray:
    mapped = np.asarray(points, dtype=np.float64).copy()
    height, width = raster_shape[:2]
    mapped[:, 0] = (
        float(bounds["left"])
        + mapped[:, 0]
        / width
        * (float(bounds["right"]) - float(bounds["left"]))
    )
    mapped[:, 1] = (
        float(bounds["top"])
        + mapped[:, 1]
        / height
        * (float(bounds["bottom"]) - float(bounds["top"]))
    )
    return mapped


def _fit_dense_silhouette_texture(
    source_rgba: np.ndarray,
    target_rgba: np.ndarray,
    source_mask: np.ndarray,
    target_mask: np.ndarray,
    source_bounds: dict[str, float],
    target_bounds: dict[str, float],
    initial_matrix: np.ndarray,
    source_contour: np.ndarray,
    target_contour: np.ndarray,
    mode: str,
) -> dict[str, Any] | None:
    try:
        sift = cv2.SIFT_create(
            nfeatures=5000,
            contrastThreshold=0.02,
            edgeThreshold=12,
        )
        source_gray = cv2.cvtColor(source_rgba[:, :, :3], cv2.COLOR_RGB2GRAY)
        target_gray = cv2.cvtColor(target_rgba[:, :, :3], cv2.COLOR_RGB2GRAY)
        source_keypoints, source_descriptors = sift.detectAndCompute(
            source_gray,
            source_mask * 255,
        )
        target_keypoints, target_descriptors = sift.detectAndCompute(
            target_gray,
            target_mask * 255,
        )
        if (
            source_descriptors is None
            or target_descriptors is None
            or len(source_keypoints) < 20
            or len(target_keypoints) < 20
        ):
            return None

        matcher = cv2.BFMatcher(cv2.NORM_L2)
        forward = matcher.knnMatch(source_descriptors, target_descriptors, k=2)
        reverse = matcher.knnMatch(target_descriptors, source_descriptors, k=2)
        reverse_lookup = {
            match.queryIdx: match.trainIdx
            for match, alternate in reverse
            if match.distance < 0.72 * alternate.distance
        }
        matches = [
            match
            for match, alternate in forward
            if (
                match.distance < 0.72 * alternate.distance
                and reverse_lookup.get(match.trainIdx) == match.queryIdx
            )
        ]
        if len(matches) < 20:
            return None

        source_raster_points = np.asarray(
            [item.pt for item in source_keypoints],
            dtype=np.float64,
        )
        target_raster_points = np.asarray(
            [item.pt for item in target_keypoints],
            dtype=np.float64,
        )
        source_document_points = _raster_points_to_document(
            source_raster_points,
            source_rgba.shape,
            source_bounds,
        )
        target_document_points = _raster_points_to_document(
            target_raster_points,
            target_rgba.shape,
            target_bounds,
        )
        src = np.asarray(
            [source_document_points[item.queryIdx] for item in matches],
            dtype=np.float64,
        )
        dst = np.asarray(
            [target_document_points[item.trainIdx] for item in matches],
            dtype=np.float64,
        )

        target_diagonal = float(np.linalg.norm(np.ptp(target_contour, axis=0)))
        initial_errors = np.linalg.norm(
            transform_points(initial_matrix, src) - dst,
            axis=1,
        )
        initial_limit = max(120.0, target_diagonal * 0.08)
        initial_candidates = initial_errors <= initial_limit
        if np.count_nonzero(initial_candidates) >= 20:
            src = src[initial_candidates]
            dst = dst[initial_candidates]

        document_per_pixel = max(
            (float(target_bounds["right"]) - float(target_bounds["left"]))
            / target_rgba.shape[1],
            (float(target_bounds["bottom"]) - float(target_bounds["top"]))
            / target_rgba.shape[0],
        )
        ransac_threshold = max(2.0, document_per_pixel * 1.35)
        affine, inliers = cv2.estimateAffinePartial2D(
            src,
            dst,
            method=cv2.RANSAC,
            ransacReprojThreshold=ransac_threshold,
            maxIters=10000,
            confidence=0.999,
            refineIters=50,
        )
        if affine is None or inliers is None:
            return None
        inlier_mask = np.asarray(inliers).reshape(-1).astype(bool)
        inlier_count = int(np.count_nonzero(inlier_mask))
        if inlier_count < 15 or inlier_count / len(src) < 0.35:
            return None

        similarity = _as_homography(affine)
        if similarity is None:
            return None
        if mode == "translation":
            matrix = _weighted_translation_matrix(
                src[inlier_mask],
                dst[inlier_mask],
                np.ones(inlier_count, dtype=np.float64),
            )
            model = "translation"
        else:
            matrix = similarity
            model = "similarity"
        _validate_matrix(matrix, model)

        initial_scale = float(np.linalg.norm(initial_matrix[:2, 0]))
        dense_scale = float(np.linalg.norm(matrix[:2, 0]))
        initial_angle = math.atan2(initial_matrix[1, 0], initial_matrix[0, 0])
        dense_angle = math.atan2(matrix[1, 0], matrix[0, 0])
        scale_delta = abs(math.log(dense_scale / max(initial_scale, 1e-8)))
        angle_delta = abs(math.atan2(
            math.sin(dense_angle - initial_angle),
            math.cos(dense_angle - initial_angle),
        ))
        source_center = np.median(source_contour, axis=0).reshape(1, 2)
        center_shift = float(
            np.linalg.norm(
                transform_points(matrix, source_center)
                - transform_points(initial_matrix, source_center)
            )
        )
        if (
            scale_delta > math.log(1.08)
            or angle_delta > math.radians(5.0)
            or center_shift > max(30.0, target_diagonal * 0.05)
        ):
            return None

        residuals = np.linalg.norm(transform_points(matrix, src) - dst, axis=1)
        inlier_residuals = residuals[inlier_mask]
        dense_median = float(np.median(inlier_residuals))
        dense_p90 = float(np.percentile(inlier_residuals, 90))
        if dense_median > 2.0 or dense_p90 > max(4.0, ransac_threshold):
            return None

        metrics = _model_metrics(
            matrix,
            src,
            dst,
            inlier_mask,
            max(float(np.linalg.norm(np.ptp(dst, axis=0))), 1.0),
        )
        contour_trimmed, contour_median = _trimmed_contour_distance(
            transform_points(matrix, source_contour),
            target_contour,
        )
        support = min(1.0, inlier_count / 80.0)
        inlier_ratio = inlier_count / len(src)
        precision = max(0.0, 1.0 - dense_median / 2.0)
        confidence = float(
            np.clip(
                0.50
                + 0.22 * support
                + 0.18 * min(1.0, inlier_ratio / 0.70)
                + 0.10 * precision,
                0.0,
                1.0,
            )
        )
        return {
            "model": model,
            "modelLabel": (
                f"整体轮廓优先 · 密集纹理配准 · {MODEL_LABELS[model]}"
            ),
            "matrix": matrix.tolist(),
            "confidence": confidence,
            "matchedPoints": int(len(src)),
            "inlierPoints": inlier_count,
            **metrics,
            "alignmentFocus": "silhouette",
            "alignmentMethod": "silhouette_dense_texture",
            "denseMatchCount": int(len(matches)),
            "denseCandidateCount": int(len(src)),
            "denseInlierCount": inlier_count,
            "denseInlierRatio": float(inlier_ratio),
            "denseMedianErrorPx": dense_median,
            "denseP90ErrorPx": dense_p90,
            "denseScaleDelta": float(scale_delta),
            "denseAngleDeltaDegrees": float(math.degrees(angle_delta)),
            "denseCenterShiftPx": center_shift,
            "contourRefinementApplied": False,
            "contourTrimmedMeanErrorPx": contour_trimmed,
            "contourMedianErrorPx": contour_median,
            "contourNormalizedError": contour_trimmed / target_diagonal,
            "silhouetteMismatch": False,
            "torsoPoseMismatch": False,
            "refinementApplied": False,
            "landmarks": {
                "source": src[inlier_mask][:: max(1, inlier_count // 80)]
                .round(3)
                .tolist(),
                "target": dst[inlier_mask][:: max(1, inlier_count // 80)]
                .round(3)
                .tolist(),
                "indices": ["dense_texture"],
            },
        }
    except (cv2.error, np.linalg.LinAlgError, ValueError):
        return None


def _trimmed_contour_distance(
    source: np.ndarray,
    target: np.ndarray,
    keep_ratio: float = 0.70,
) -> tuple[float, float]:
    chunks = np.array_split(source, max(1, int(math.ceil(len(source) / 160))))
    distances = np.concatenate(
        [
            np.sqrt(
                np.min(
                    np.sum(
                        np.square(chunk[:, None, :] - target[None, :, :]),
                        axis=2,
                    ),
                    axis=1,
                )
            )
            for chunk in chunks
        ]
    )
    keep_count = max(20, min(len(distances), int(len(distances) * keep_ratio)))
    trimmed = np.partition(distances, keep_count - 1)[:keep_count]
    return float(np.mean(trimmed)), float(np.median(distances))


def _silhouette_face_correspondences(
    source_pose: PoseResult,
    target_pose: PoseResult,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    if (
        source_pose.face_points is None
        or target_pose.face_points is None
        or source_pose.face_weights is None
        or target_pose.face_weights is None
        or source_pose.face_anchor_ids is None
        or target_pose.face_anchor_ids is None
    ):
        return None
    source_lookup = {
        anchor_id: index
        for index, anchor_id in enumerate(source_pose.face_anchor_ids)
    }
    target_lookup = {
        anchor_id: index
        for index, anchor_id in enumerate(target_pose.face_anchor_ids)
    }
    common = [
        anchor_id
        for anchor_id, _ in FACE_MESH_ANCHORS
        if anchor_id in source_lookup and anchor_id in target_lookup
    ]
    if len(common) < 8:
        return None
    source_indices = [source_lookup[item] for item in common]
    target_indices = [target_lookup[item] for item in common]
    return (
        source_pose.face_points[source_indices],
        target_pose.face_points[target_indices],
        np.minimum(
            source_pose.face_weights[source_indices],
            target_pose.face_weights[target_indices],
        ),
    )


def _refine_silhouette_translation(
    matrix: np.ndarray,
    source_contour: np.ndarray,
    target_contour: np.ndarray,
    face_correspondences: tuple[np.ndarray, np.ndarray, np.ndarray] | None,
) -> tuple[np.ndarray, dict[str, Any]]:
    transformed = transform_points(matrix, source_contour)
    initial_trimmed, initial_median = _trimmed_contour_distance(
        transformed,
        target_contour,
    )
    target_diagonal = float(np.linalg.norm(np.ptp(target_contour, axis=0)))
    if target_diagonal < 10.0:
        raise AlignmentError("人物轮廓分布过于集中，无法稳定计算变换。")

    if face_correspondences is not None:
        face_src, face_dst, face_weights = face_correspondences
        face_diagonal = float(np.linalg.norm(np.ptp(face_dst, axis=0)))
        maximum_shift = min(
            target_diagonal * 0.025,
            max(6.0, face_diagonal * 0.08),
        )
    else:
        face_src = face_dst = face_weights = None
        face_diagonal = 0.0
        maximum_shift = target_diagonal * 0.05
    maximum_shift = float(np.clip(maximum_shift, 2.0, 120.0))

    best_score = initial_trimmed
    best_shift = np.zeros(2, dtype=np.float64)
    search_step = maximum_shift / 4.0
    search_center = np.zeros(2, dtype=np.float64)
    for level in range(3):
        radius = maximum_shift if level == 0 else search_step * 2.0
        offsets = np.arange(-radius, radius + search_step * 0.25, search_step)
        for offset_x in offsets:
            for offset_y in offsets:
                shift = search_center + [offset_x, offset_y]
                score, _ = _trimmed_contour_distance(
                    transformed + shift,
                    target_contour,
                )
                if score < best_score:
                    best_score = score
                    best_shift = np.asarray(shift, dtype=np.float64)
        search_center = best_shift.copy()
        search_step /= 3.0

    improvement = (
        (initial_trimmed - best_score) / max(initial_trimmed, 1e-6)
    )
    candidate = matrix.copy()
    candidate[:2, 2] += best_shift
    face_before = None
    face_after = None
    candidate_face_after = None
    face_protected = True
    if face_src is not None and face_dst is not None and face_weights is not None:
        face_before = _weighted_median(
            np.linalg.norm(transform_points(matrix, face_src) - face_dst, axis=1),
            face_weights,
        )
        candidate_face_after = _weighted_median(
            np.linalg.norm(
                transform_points(candidate, face_src) - face_dst,
                axis=1,
            ),
            face_weights,
        )
        face_allowance = max(2.0, face_diagonal * 0.08)
        face_protected = candidate_face_after <= face_before + face_allowance

    applied = bool(
        improvement >= 0.025
        and np.linalg.norm(best_shift) >= 0.35
        and face_protected
    )
    if not applied:
        candidate = matrix
        best_score = initial_trimmed
        best_shift = np.zeros(2, dtype=np.float64)
        face_after = face_before
    else:
        face_after = candidate_face_after

    _, final_median = _trimmed_contour_distance(
        transform_points(candidate, source_contour),
        target_contour,
    )
    return candidate, {
        "contourRefinementApplied": applied,
        "contourInitialTrimmedMeanErrorPx": initial_trimmed,
        "contourTrimmedMeanErrorPx": best_score,
        "contourMedianErrorPx": final_median,
        "contourImprovement": float(
            (initial_trimmed - best_score) / max(initial_trimmed, 1e-6)
        ),
        "contourShiftPx": best_shift.round(3).tolist(),
        "contourFaceErrorBeforePx": face_before,
        "contourFaceErrorAfterPx": face_after,
        "contourCandidateFaceErrorPx": candidate_face_after,
        "contourFaceProtected": face_protected,
        "contourNormalizedError": best_score / target_diagonal,
    }


def _fit_silhouette_priority(
    source_pose: PoseResult,
    target_pose: PoseResult,
    source_rgba: np.ndarray,
    target_rgba: np.ndarray,
    source_bounds: dict[str, float],
    target_bounds: dict[str, float],
    mode: str,
) -> dict[str, Any]:
    if mode not in {"auto", "translation", "similarity", "affine", "perspective"}:
        raise AlignmentError(f"不支持的变换模式：{mode}")
    source_contour = _primary_person_contour(
        source_pose,
        source_rgba.shape,
        source_bounds,
    )
    target_contour = _primary_person_contour(
        target_pose,
        target_rgba.shape,
        target_bounds,
    )
    effective_mode = "translation" if mode == "translation" else "similarity"
    face_correspondences = _silhouette_face_correspondences(
        source_pose,
        target_pose,
    )
    if face_correspondences is not None:
        src, dst, weights = face_correspondences
        result = estimate_from_points(
            src,
            dst,
            mode=effective_mode,
            visibility=np.ones(len(src), dtype=np.float64),
            weights=weights,
        )
        matrix = np.asarray(result["matrix"], dtype=np.float64)
        matrix, face_refinement = _try_refine_face_translation(
            source_rgba,
            target_rgba,
            source_bounds,
            target_bounds,
            src,
            dst,
            weights,
            matrix,
        )
        result.update(face_refinement)
        anchor_method = "face_constrained"
    else:
        indices = _shared_visible_indices(
            source_pose,
            target_pose,
            BODY_INDICES,
            minimum_visibility=0.35,
        )
        if len(indices) < 3:
            raise AlignmentError(
                "整体轮廓需要可用的人物分割，并至少需要 3 个共同人体关键点"
                "来确定初始尺度和角度。"
            )
        src = source_pose.points[indices]
        dst = target_pose.points[indices]
        weights = np.minimum(
            source_pose.visibility[indices],
            target_pose.visibility[indices],
        )
        result = estimate_from_points(
            src,
            dst,
            mode=effective_mode,
            visibility=weights,
        )
        matrix = np.asarray(result["matrix"], dtype=np.float64)
        anchor_method = "pose_constrained"
        result["refinementApplied"] = False

    source_mask = _primary_person_mask(
        source_pose,
        source_rgba.shape,
        source_bounds,
    )
    target_mask = _primary_person_mask(
        target_pose,
        target_rgba.shape,
        target_bounds,
    )
    dense_result = _fit_dense_silhouette_texture(
        source_rgba,
        target_rgba,
        source_mask,
        target_mask,
        source_bounds,
        target_bounds,
        matrix,
        source_contour,
        target_contour,
        effective_mode,
    )
    if dense_result is not None:
        return dense_result

    matrix, contour_metrics = _refine_silhouette_translation(
        matrix,
        source_contour,
        target_contour,
        face_correspondences,
    )
    anchor_diagonal = float(np.linalg.norm(np.ptp(dst, axis=0)))
    anchor_errors = np.linalg.norm(transform_points(matrix, src) - dst, axis=1)
    inlier_limit = max(
        2.0,
        anchor_diagonal * 0.025,
        _weighted_median(anchor_errors, weights) * 2.8,
    )
    anchor_inliers = anchor_errors <= inlier_limit
    result.update(
        _model_metrics(
            matrix,
            src,
            dst,
            anchor_inliers,
            anchor_diagonal,
            weights,
        )
    )
    result["inlierPoints"] = int(np.sum(anchor_inliers))
    result["matrix"] = matrix.tolist()
    result.update(contour_metrics)
    contour_compatibility = math.exp(
        -6.0 * contour_metrics["contourNormalizedError"]
    )
    result["confidence"] = float(
        np.clip(result["confidence"] * contour_compatibility, 0.0, 1.0)
    )
    result["alignmentFocus"] = "silhouette"
    result["alignmentMethod"] = f"silhouette_{anchor_method}"
    result["modelLabel"] = (
        "整体轮廓优先 · "
        f"{'面部约束轮廓' if face_correspondences is not None else '姿态约束轮廓'}"
        f" · {MODEL_LABELS[result['model']]}"
    )
    result["silhouetteMismatch"] = bool(
        contour_metrics["contourNormalizedError"] > 0.035
    )
    # Keep the old warning field for an older panel talking to the new service.
    result["torsoPoseMismatch"] = result["silhouetteMismatch"]
    result["landmarks"] = {
        "source": source_contour[:: max(1, len(source_contour) // 80)]
        .round(3)
        .tolist(),
        "target": target_contour[:: max(1, len(target_contour) // 80)]
        .round(3)
        .tolist(),
        "indices": ["silhouette"],
    }
    return result


def _align_requested_silhouette_priority(
    source_pose: PoseResult,
    target_pose: PoseResult,
    source_rgba: np.ndarray,
    target_rgba: np.ndarray,
    source_bounds: dict[str, float],
    target_bounds: dict[str, float],
    priority: str,
    mode: str,
) -> dict[str, Any]:
    if priority != "silhouette":
        raise AlignmentError(f"不支持的轮廓对齐优先级：{priority}")
    result = _fit_silhouette_priority(
        source_pose,
        target_pose,
        source_rgba,
        target_rgba,
        source_bounds,
        target_bounds,
        mode,
    )
    result["priorityRequested"] = priority
    result["priorityUsed"] = priority
    result["priorityLabel"] = PRIORITY_LABELS[priority]
    result["priorityFallback"] = False
    return result


def align_people(
    source_rgba: np.ndarray,
    target_rgba: np.ndarray,
    source_bounds: dict[str, float],
    target_bounds: dict[str, float],
    mode: str,
    estimator: MediaPipePoseEstimator,
    priority: str = "smart",
) -> dict[str, Any]:
    if priority == "torso":
        priority = "silhouette"
    if priority not in {"smart", "face", "silhouette"}:
        raise AlignmentError(f"不支持的对齐优先级：{priority}")

    source_pose = estimator.detect(source_rgba)
    target_pose = estimator.detect(target_rgba)
    source_pose = map_pose_to_document(
        source_pose, source_rgba.shape[1], source_rgba.shape[0], source_bounds
    )
    target_pose = map_pose_to_document(
        target_pose, target_rgba.shape[1], target_rgba.shape[0], target_bounds
    )

    if priority not in {"smart", "face"}:
        return _align_requested_silhouette_priority(
            source_pose,
            target_pose,
            source_rgba,
            target_rgba,
            source_bounds,
            target_bounds,
            priority,
            mode,
        )

    if (
        source_pose.face_points is not None
        and target_pose.face_points is not None
        and source_pose.face_weights is not None
        and target_pose.face_weights is not None
        and source_pose.face_anchor_ids is not None
        and target_pose.face_anchor_ids is not None
    ):
        source_lookup = {
            anchor_id: index
            for index, anchor_id in enumerate(source_pose.face_anchor_ids)
        }
        target_lookup = {
            anchor_id: index
            for index, anchor_id in enumerate(target_pose.face_anchor_ids)
        }
        common_anchor_ids = [
            anchor_id
            for anchor_id, _ in FACE_MESH_ANCHORS
            if anchor_id in source_lookup and anchor_id in target_lookup
        ]
        dense_minimum = 4 if mode == "translation" else 8
        if len(common_anchor_ids) >= dense_minimum:
            source_indices = [source_lookup[item] for item in common_anchor_ids]
            target_indices = [target_lookup[item] for item in common_anchor_ids]
            face_src = source_pose.face_points[source_indices]
            face_dst = target_pose.face_points[target_indices]
            face_weights = np.minimum(
                source_pose.face_weights[source_indices],
                target_pose.face_weights[target_indices],
            )
            face_mode = "translation" if mode == "translation" else "similarity"
            try:
                result = estimate_from_points(
                    face_src,
                    face_dst,
                    mode=face_mode,
                    visibility=np.ones(len(face_src), dtype=np.float64),
                    weights=face_weights,
                )
                matrix = np.asarray(result["matrix"], dtype=np.float64)
                matrix, refinement = _try_refine_face_translation(
                    source_rgba,
                    target_rgba,
                    source_bounds,
                    target_bounds,
                    face_src,
                    face_dst,
                    face_weights,
                    matrix,
                )
                if refinement["refinementApplied"]:
                    face_diagonal = float(np.linalg.norm(np.ptp(face_dst, axis=0)))
                    errors = np.linalg.norm(
                        transform_points(matrix, face_src) - face_dst,
                        axis=1,
                    )
                    inlier_limit = max(
                        2.0,
                        face_diagonal * 0.025,
                        _weighted_median(errors, face_weights) * 2.8,
                    )
                    inliers = errors <= inlier_limit
                    result.update(
                        _model_metrics(
                            matrix,
                            face_src,
                            face_dst,
                            inliers,
                            face_diagonal,
                            face_weights,
                        )
                    )
                    result["matrix"] = matrix.tolist()
                    result["inlierPoints"] = int(np.sum(inliers))
                result.update(refinement)
                result["alignmentFocus"] = "face"
                result["alignmentMethod"] = "face_mesh_weighted"
                crop_guided = (
                    source_pose.face_detection == "pose_guided_crop"
                    or target_pose.face_detection == "pose_guided_crop"
                )
                result["modelLabel"] = (
                    "面部优先 · "
                    f"{'局部放大密集关键点' if crop_guided else '密集关键点'} · "
                    f"{MODEL_LABELS[result['model']]}"
                )
                result["faceDetectionMethod"] = {
                    "source": source_pose.face_detection,
                    "target": target_pose.face_detection,
                }
                result["headPoseMismatch"] = bool(result["normalizedError"] > 0.055)
                result["landmarks"] = {
                    "source": face_src.round(3).tolist(),
                    "target": face_dst.round(3).tolist(),
                    "indices": common_anchor_ids,
                    "weights": face_weights.round(3).tolist(),
                }
                result["priorityRequested"] = priority
                result["priorityUsed"] = "face"
                result["priorityLabel"] = PRIORITY_LABELS["face"]
                result["priorityFallback"] = False
                return result
            except AlignmentError:
                pass

    face_indices = _shared_visible_indices(
        source_pose,
        target_pose,
        FACE_INDICES,
        minimum_visibility=0.25,
    )
    face_minimum = 2 if mode == "translation" else 3
    if len(face_indices) >= face_minimum:
        face_src = source_pose.points[face_indices]
        face_dst = target_pose.points[face_indices]
        face_visibility = np.minimum(
            source_pose.visibility[face_indices],
            target_pose.visibility[face_indices],
        )
        face_mode = "translation" if mode == "translation" else "similarity"
        try:
            result = estimate_from_points(
                face_src,
                face_dst,
                mode=face_mode,
                visibility=face_visibility,
            )
            result["alignmentFocus"] = "face"
            result["alignmentMethod"] = "pose_face_fallback"
            result["refinementApplied"] = False
            result["modelLabel"] = f"面部优先 · {result['modelLabel']}"
            result["landmarks"] = {
                "source": face_src.round(3).tolist(),
                "target": face_dst.round(3).tolist(),
                "indices": face_indices,
            }
            result["priorityRequested"] = priority
            result["priorityUsed"] = "face"
            result["priorityLabel"] = PRIORITY_LABELS["face"]
            result["priorityFallback"] = False
            return result
        except AlignmentError:
            # Fall back to the body only when facial points cannot form a stable model.
            pass

    indices = _shared_visible_indices(
        source_pose,
        target_pose,
        BODY_INDICES,
        minimum_visibility=0.35,
    )

    if len(indices) < 3:
        raise AlignmentError(
            "面部共同关键点不足，身体也没有至少 3 个可用对应点。"
        )

    src = source_pose.points[indices]
    dst = target_pose.points[indices]
    visibility = np.minimum(
        source_pose.visibility[indices], target_pose.visibility[indices]
    )
    result = estimate_from_points(src, dst, mode=mode, visibility=visibility)
    result["alignmentFocus"] = "body"
    result["alignmentMethod"] = "body_fallback"
    result["refinementApplied"] = False
    result["modelLabel"] = f"身体回退 · {result['modelLabel']}"
    result["landmarks"] = {
        "source": src.round(3).tolist(),
        "target": dst.round(3).tolist(),
        "indices": indices,
    }
    result["priorityRequested"] = priority
    result["priorityUsed"] = "full_body"
    result["priorityLabel"] = PRIORITY_LABELS["full_body"]
    result["priorityFallback"] = True
    if priority == "face":
        result["modelLabel"] = (
            f"面部不可用 · 全身回退 · {MODEL_LABELS[result['model']]}"
        )
    return result


def _shared_visible_indices(
    source_pose: PoseResult,
    target_pose: PoseResult,
    candidates: tuple[int, ...],
    minimum_visibility: float,
) -> list[int]:
    indices: list[int] = []
    for index in candidates:
        if (
            source_pose.visibility[index] >= minimum_visibility
            and target_pose.visibility[index] >= minimum_visibility
            and np.all(np.isfinite(source_pose.points[index]))
            and np.all(np.isfinite(target_pose.points[index]))
        ):
            indices.append(index)
    return indices


def warp_rgba(
    source_rgba: np.ndarray,
    matrix: np.ndarray,
    source_bounds: dict[str, float],
    document_size: dict[str, int],
    interpolation: str = "lanczos",
) -> tuple[np.ndarray, dict[str, int]]:
    matrix = np.asarray(matrix, dtype=np.float64)
    _validate_matrix(matrix, "perspective")

    left = float(source_bounds["left"])
    top = float(source_bounds["top"])
    right = float(source_bounds["right"])
    bottom = float(source_bounds["bottom"])
    corners = np.array(
        [[left, top], [right, top], [right, bottom], [left, bottom]],
        dtype=np.float64,
    )
    transformed = transform_points(matrix, corners)

    doc_width = int(document_size["width"])
    doc_height = int(document_size["height"])
    out_left = max(0, int(math.floor(np.min(transformed[:, 0]))) - 2)
    out_top = max(0, int(math.floor(np.min(transformed[:, 1]))) - 2)
    out_right = min(doc_width, int(math.ceil(np.max(transformed[:, 0]))) + 2)
    out_bottom = min(doc_height, int(math.ceil(np.max(transformed[:, 1]))) + 2)
    out_width = out_right - out_left
    out_height = out_bottom - out_top
    if out_width <= 0 or out_height <= 0:
        raise AlignmentError("对齐结果完全位于画布之外。")
    if out_width * out_height > 120_000_000:
        raise AlignmentError("变换后的图层区域超过 1.2 亿像素，已停止以避免内存不足。")

    source_to_document = np.array(
        [[1.0, 0.0, left], [0.0, 1.0, top], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    document_to_output = np.array(
        [[1.0, 0.0, -out_left], [0.0, 1.0, -out_top], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    local_matrix = document_to_output @ matrix @ source_to_document

    interpolation_flag = {
        "nearest": cv2.INTER_NEAREST,
        "linear": cv2.INTER_LINEAR,
        "cubic": cv2.INTER_CUBIC,
        "lanczos": cv2.INTER_LANCZOS4,
    }.get(interpolation, cv2.INTER_LANCZOS4)
    warped = _warp_premultiplied(
        source_rgba, local_matrix, (out_width, out_height), interpolation_flag
    )
    return warped, {
        "left": out_left,
        "top": out_top,
        "width": out_width,
        "height": out_height,
    }


def _warp_premultiplied(
    rgba: np.ndarray,
    matrix: np.ndarray,
    output_size: tuple[int, int],
    interpolation_flag: int,
) -> np.ndarray:
    source = rgba.astype(np.float32) / 255.0
    alpha = source[:, :, 3:4]
    premultiplied = np.concatenate([source[:, :, :3] * alpha, alpha], axis=2)
    warped = cv2.warpPerspective(
        premultiplied,
        matrix,
        output_size,
        flags=interpolation_flag,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0.0, 0.0, 0.0, 0.0),
    )
    warped_alpha = np.clip(warped[:, :, 3:4], 0.0, 1.0)
    rgb = np.divide(
        warped[:, :, :3],
        np.maximum(warped_alpha, 1e-6),
        out=np.zeros_like(warped[:, :, :3]),
        where=warped_alpha > 1e-6,
    )
    result = np.concatenate([np.clip(rgb, 0.0, 1.0), warped_alpha], axis=2)
    return np.round(result * 255.0).astype(np.uint8)
