"""Independent multi-person detection, explicit pairing and masked rendering."""

from __future__ import annotations

import base64
import copy
from dataclasses import dataclass
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))
from alignment import (  # noqa: E402
    AlignmentError, PoseResult, align_people, warp_rgba,
    _composite_rgba_for_detection, _detect_pose_guided_face_mesh,
)

MAX_PEOPLE = 4
VERSION = "2.0.0"


@dataclass
class Person:
    id: int
    pose: PoseResult
    box: tuple[int, int, int, int]


def exclusive_masks(masks: list[np.ndarray]) -> list[np.ndarray]:
    """Give overlapping pixels to one person; never multiply the same body."""
    stack = np.clip(np.stack(masks), 0, 1)
    owner = stack.argmax(axis=0)
    return [np.where(owner == i, mask, 0).astype(np.float32)
            for i, mask in enumerate(stack)]


def mask_box(mask: np.ndarray) -> tuple[int, int, int, int]:
    y, x = np.nonzero(mask > 0.35)
    if len(x) < 100:
        raise AlignmentError("人物分割面积过小，请放大人物或单独拆层。")
    pad = max(4, round(max(mask.shape) * 0.01))
    return (max(0, int(x.min()) - pad), max(0, int(y.min()) - pad),
            min(mask.shape[1], int(x.max()) + pad + 1),
            min(mask.shape[0], int(y.max()) + pad + 1))


def independent_proposals(candidates, meshes):
    """Remove faceless crop artefacts largely explained by confirmed people."""
    confirmed = [candidate[2] > .5 for candidate, mesh in zip(candidates, meshes) if mesh is not None]
    if not confirmed:
        return candidates, meshes
    covered = np.logical_or.reduce(confirmed)
    kept = []
    for index, (candidate, mesh) in enumerate(zip(candidates, meshes)):
        mask = candidate[2] > .5
        area = np.count_nonzero(mask)
        explained = np.count_nonzero(mask & covered) / max(1, area)
        # A separate body-only person survives. A second face always survives,
        # even when two real people overlap. Filter before exclusive ownership.
        if mesh is not None or explained < .70:
            kept.append(index)
    return [candidates[i] for i in kept], [meshes[i] for i in kept]


class MultiDetector:
    def __init__(self, model_path: Path):
        import mediapipe as mp
        self.mp = mp
        if not model_path.is_file():
            raise AlignmentError("缺少多人模型，请运行 multiperson/install-model.ps1。")
        # Asset bytes avoid MediaPipe's Windows Unicode path limitation.
        options = mp.tasks.vision.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_buffer=model_path.read_bytes()),
            running_mode=mp.tasks.vision.RunningMode.IMAGE,
            num_poses=MAX_PEOPLE, min_pose_detection_confidence=0.35,
            min_pose_presence_confidence=0.35, output_segmentation_masks=True,
        )
        self.pose = mp.tasks.vision.PoseLandmarker.create_from_options(options)
        self.face = mp.solutions.face_mesh.FaceMesh(
            static_image_mode=True, max_num_faces=MAX_PEOPLE,
            refine_landmarks=True, min_detection_confidence=0.35,
        )

    def close(self):
        self.pose.close()
        self.face.close()

    def detect(self, rgba: np.ndarray) -> list[Person]:
        rgb = np.ascontiguousarray(_composite_rgba_for_detection(rgba))
        height, width = rgba.shape[:2]
        regions = [(0, 0, width, height)]
        # The global 224px detector can miss side-by-side people. Overlapping
        # strips recover small people while keeping each person's whole height.
        if width >= height * 0.85:
            side = min(width, round(height*1.3))
            steps = max(2, int(np.ceil((width-side)/(side*.6)))+1)
            for x in np.linspace(0, width-side, steps):
                regions.append((round(x), 0, round(x)+side, height))
        else:
            for y in (0, .34):
                regions.append((0, round(height*y), width, min(height, round(height*(y+.66)))))
        candidates = []
        for left, top, right, bottom in regions:
            crop = np.ascontiguousarray(rgb[top:bottom, left:right])
            result = self.pose.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=crop))
            if not result.segmentation_masks:
                continue
            for landmarks, segmented in zip(result.pose_landmarks, result.segmentation_masks):
                points = np.array([[p.x*(right-left)+left, p.y*(bottom-top)+top] for p in landmarks], dtype=np.float64)
                visibility = np.array([min(p.visibility, p.presence) for p in landmarks])
                mask = np.zeros((height, width), np.float32)
                mask[top:bottom, left:right] = segmented.numpy_view()
                candidate = (points, visibility, mask)
                duplicate = None
                for index, previous in enumerate(candidates):
                    old = previous[0]
                    head_span = max(12., np.linalg.norm(points[7]-points[8]), np.linalg.norm(old[7]-old[8]))
                    if np.linalg.norm(points[0]-old[0]) < head_span*.65:
                        duplicate = index
                        break
                if duplicate is None:
                    candidates.append(candidate)
                elif np.count_nonzero(mask > .5) > np.count_nonzero(candidates[duplicate][2] > .5):
                    candidates[duplicate] = candidate
        if not candidates:
            raise AlignmentError("未检测到可分离的人物。请使用更清晰的半身或全身图，或先在 PS 中拆分人物图层。")
        meshes = []
        for points, _, _ in candidates:
            mesh = _detect_pose_guided_face_mesh(self.face, rgb, points)
            # A miss from the frozen helper is (None, None, None), not None.
            if mesh is not None and any(value is None for value in mesh):
                mesh = None
            # Reject a neighbouring face accidentally selected from the expanded crop.
            if mesh is not None:
                face_points, weights, ids = mesh
                nose = face_points[ids.index(1)] if 1 in ids else np.median(face_points, axis=0)
                span = max(12., float(np.linalg.norm(points[7] - points[8])))
                if np.linalg.norm(nose - points[0]) > span * 0.85:
                    mesh = None
            meshes.append(mesh)
        candidates, meshes = independent_proposals(candidates, meshes)
        if len(candidates) > MAX_PEOPLE:
            raise AlignmentError("检测人物超过 4 人，请在 PS 中裁小范围或分批处理。")
        masks = exclusive_masks([candidate[2] for candidate in candidates])
        people = []
        for (points, visibility, _), mask, mesh in zip(candidates, masks, meshes):
            mask *= rgba[:, :, 3].astype(np.float32) / 255
            try:
                box = mask_box(mask)
            except AlignmentError:
                continue
            pose = PoseResult(points, visibility, mask)
            if mesh is not None:
                pose.face_points, pose.face_weights, pose.face_anchor_ids = mesh
                pose.face_detection = "pose_guided_crop"
            people.append(Person(0, pose, box))
        if not people:
            raise AlignmentError("人物分割不完整，无法安全拆分输出。请先手动拆层。")
        people.sort(key=lambda p: (float(p.pose.points[0, 0]), float(p.pose.points[0, 1])))
        for index, person in enumerate(people, 1):
            person.id = index
        return people


def _png_url(image: np.ndarray) -> str:
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise AlignmentError("预览图编码失败。")
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def describe_people(rgba: np.ndarray, people: list[Person], prefix: str) -> dict:
    rgb = _composite_rgba_for_detection(rgba)
    scale = min(1., 640 / max(rgb.shape[:2]))
    overview = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), None, fx=scale, fy=scale)
    descriptions = []
    for person in people:
        left, top, right, bottom = person.box
        color = (82, 202, 118) if prefix == "A" else (255, 168, 49)
        p1, p2 = (round(left*scale), round(top*scale)), (round(right*scale)-1, round(bottom*scale)-1)
        cv2.rectangle(overview, p1, p2, color, 2)
        label_y = max(19, p1[1] + 19)
        cv2.putText(overview, f"{prefix}{person.id}", (p1[0]+3, label_y), cv2.FONT_HERSHEY_SIMPLEX, .6, (0,0,0), 4)
        cv2.putText(overview, f"{prefix}{person.id}", (p1[0]+3, label_y), cv2.FONT_HERSHEY_SIMPLEX, .6, color, 1)
        if person.pose.face_points is not None:
            face = person.pose.face_points
            center = (face.min(axis=0)+face.max(axis=0))/2
            side = max(32., float(np.ptp(face, axis=0).max())*1.9)
        else:
            center = person.pose.points[0]
            side = max(48., float(np.linalg.norm(person.pose.points[11]-person.pose.points[12]))*.9)
        # Square, head-centred avatars, not full-body thumbnails.
        transform = np.array([[144/side, 0, 72-center[0]*144/side],
                              [0, 144/side, 72-center[1]*144/side]], dtype=np.float64)
        thumb = cv2.warpAffine(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), transform, (144, 144),
                               flags=cv2.INTER_CUBIC, borderValue=(127,127,127))
        descriptions.append({"id": person.id, "box": list(person.box),
                             "faceReady": person.pose.face_points is not None,
                             "thumbnail": _png_url(thumb)})
    return {"people": descriptions, "overview": _png_url(overview)}


def validate_pairs(pairs, strategy, source_ids, target_ids) -> list[dict]:
    if strategy not in {"one-to-many", "many-to-many", "operator"}:
        raise AlignmentError("请选择一对多或多对多。")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_PEOPLE:
        raise AlignmentError("请确认 1 至 4 组人物配对。")
    used_source, used_target, clean = set(), set(), []
    for pair in pairs:
        if not isinstance(pair, dict):
            raise AlignmentError("配对格式无效。")
        source, target = pair.get("source"), pair.get("target")
        if type(source) is not int or type(target) is not int or source not in source_ids or target not in target_ids:
            raise AlignmentError("人物编号已失效，请重新检测。")
        if target in used_target:
            raise AlignmentError("同一目标人物不能重复配对。")
        if strategy == "many-to-many" and source in used_source:
            raise AlignmentError("多对多模式中，每个原人物只能使用一次。")
        used_source.add(source)
        used_target.add(target)
        clean.append({"source": source, "target": target})
    if strategy == "one-to-many" and len(used_source) != 1:
        raise AlignmentError("一对多模式只能选择一个原人物。")
    return clean


def isolate(rgba: np.ndarray, mask: np.ndarray) -> np.ndarray:
    result = rgba.copy()
    resized = cv2.resize(mask, (rgba.shape[1], rgba.shape[0]), interpolation=cv2.INTER_LINEAR)
    # Detection masks already include source alpha; min avoids squaring soft edges.
    result[:, :, 3] = np.minimum(rgba[:, :, 3], np.rint(np.clip(resized, 0, 1) * 255)).astype(np.uint8)
    return result


class PairEstimator:
    def __init__(self, source: PoseResult, target: PoseResult):
        self.poses = iter((source, target))

    def detect(self, _rgba):
        return copy.deepcopy(next(self.poses))


def align_pair(source_image, target_image, source_bounds, target_bounds,
               source: Person, target: Person, priority: str, mode="auto") -> dict:
    if priority not in {"face", "silhouette"}:
        raise AlignmentError("不支持的对齐优先级。")
    if mode not in {"auto", "translation", "similarity", "affine", "perspective"}:
        raise AlignmentError("不支持的变换模式。")
    if priority == "face" and (source.pose.face_points is None or target.pose.face_points is None):
        raise AlignmentError("该配对面部密集点不足。请改用整体轮廓或使用更清晰的照片。")
    # Feed one selected pose at a time into the UNMODIFIED 1.0.10 fitter.
    result = align_people(
        isolate(source_image, source.pose.mask), isolate(target_image, target.pose.mask),
        source_bounds, target_bounds, mode, PairEstimator(source.pose, target.pose), priority,
    )
    if priority == "face" and result.get("alignmentMethod") != "face_mesh_weighted":
        raise AlignmentError("密集面部拟合失败，已停止该组，避免自动回退造成错误人物对齐。")
    return result


def _validate_render(rgba, source_bounds, document, interpolation):
    if interpolation not in {"lanczos", "cubic", "linear", "nearest"}:
        raise AlignmentError("插值方式无效。")
    if not isinstance(document, dict) or any(type(document.get(k)) is not int or not 0 < document[k] <= 300000 for k in ("width", "height")):
        raise AlignmentError("文档尺寸无效。")
    height, width = rgba.shape[:2]
    if abs(source_bounds["right"] - source_bounds["left"] - width) > 0.01 or abs(source_bounds["bottom"] - source_bounds["top"] - height) > 0.01:
        raise AlignmentError("输出必须使用原分辨率像素，请重新读取原人物图层。")


def render_original(rgba, source_bounds, matrix, document, interpolation="lanczos"):
    _validate_render(rgba, source_bounds, document, interpolation)
    return warp_rgba(rgba, np.asarray(matrix, dtype=np.float64), source_bounds, document, interpolation)


def render_person(rgba, source_bounds, mask, matrix, document, interpolation="lanczos"):
    _validate_render(rgba, source_bounds, document, interpolation)
    isolated = isolate(rgba, mask)
    # Cropping avoids a huge transparent group canvas per output person.
    y, x = np.nonzero(isolated[:, :, 3] > 0)
    if not len(x):
        raise AlignmentError("人物蒙版为空。")
    x0, x1, y0, y1 = int(x.min()), int(x.max())+1, int(y.min()), int(y.max())+1
    bounds = {"left": source_bounds["left"]+x0, "top": source_bounds["top"]+y0,
              "right": source_bounds["left"]+x1, "bottom": source_bounds["top"]+y1}
    return warp_rgba(isolated[y0:y1, x0:x1], np.asarray(matrix, dtype=np.float64), bounds, document, interpolation)
