import copy
import hashlib
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "multiperson"))
from engine import (AlignmentError, Person, PoseResult, exclusive_masks, isolate,
                    validate_pairs, align_pair, render_person)
from alignment import FACE_MESH_ANCHORS, transform_points
from server_multi import MultiApplication, MultiHandler, checked_image
from http.server import ThreadingHTTPServer
from protocol import ProtocolError, encode_packet, decode_packet


def image_meta(image, left=0, top=0):
    h, w = image.shape[:2]
    return {"width": w, "height": h, "components": 4, "byteLength": image.size,
            "bounds": {"left": left, "top": top, "right": left+w, "bottom": top+h}}


def person(person_id=1, shift=0):
    rng = np.random.default_rng(12)
    face = rng.uniform(15, 45, (len(FACE_MESH_ANCHORS), 2)) + shift
    mask = np.ones((64, 64), dtype=np.float32)
    return Person(person_id, PoseResult(np.tile([30.+shift, 30.+shift], (33, 1)),
                  np.ones(33), mask, face, np.array([w for _, w in FACE_MESH_ANCHORS]),
                  [i for i, _ in FACE_MESH_ANCHORS], "pose_guided_crop"), (0, 0, 64, 64))


class PairingTests(unittest.TestCase):
    def test_one_to_many(self):
        pairs = [{"source": 1, "target": 1}, {"source": 1, "target": 2}]
        self.assertEqual(validate_pairs(pairs, "one-to-many", {1}, {1, 2}), pairs)

    def test_many_cross_pair(self):
        pairs = [{"source": 1, "target": 2}, {"source": 2, "target": 1}]
        self.assertEqual(validate_pairs(pairs, "many-to-many", {1, 2}, {1, 2}), pairs)

    def test_operator_pairs_are_not_reassigned(self):
        pairs = [{"source": 2, "target": 1}, {"source": 2, "target": 2}, {"source": 1, "target": 3}]
        self.assertEqual(validate_pairs(pairs, "operator", {1, 2}, {1, 2, 3}), pairs)

    def test_max_four_pairs(self):
        with self.assertRaises(AlignmentError):
            validate_pairs([{"source": 1, "target": i} for i in range(1, 6)], "operator", {1}, set(range(1, 6)))

    def test_bad_pairs(self):
        cases = [([], "one-to-many"), ([{"source": 1, "target": 3}], "many-to-many"),
                 ([{"source": True, "target": 1}], "one-to-many"),
                 ([{"source": 1, "target": 1}, {"source": 1, "target": 1}], "one-to-many"),
                 ([{"source": 1, "target": 1}, {"source": 1, "target": 2}], "many-to-many"),
                 ([{"source": 1, "target": 1}, {"source": 2, "target": 2}], "one-to-many")]
        for pairs, strategy in cases:
            with self.subTest(pairs=pairs, strategy=strategy), self.assertRaises(AlignmentError):
                validate_pairs(pairs, strategy, {1, 2}, {1, 2})

    def test_exclusive_masks(self):
        a = np.array([[.9, .2], [.5, 0]], dtype=np.float32)
        b = np.array([[.6, .8], [.5, 0]], dtype=np.float32)
        result = exclusive_masks([a, b])
        np.testing.assert_allclose(result[0]+result[1], np.maximum(a, b))
        self.assertFalse(np.any((result[0]>0)&(result[1]>0)))

    def test_original_rgb_and_alpha(self):
        rgba = np.full((10, 10, 4), 137, dtype=np.uint8)
        old = rgba.copy()
        output = isolate(rgba, np.full((10, 10), 137/255, np.float32))
        np.testing.assert_array_equal(rgba, old)
        np.testing.assert_array_equal(output, old)

    def test_face_fitter_is_read_only_and_document_coordinates(self):
        a, b = person(), person(2, 9)
        original = copy.deepcopy(a.pose)
        rgba = np.zeros((64, 64, 4), np.uint8)
        src_bounds = image_meta(rgba, 100, 200)["bounds"]
        dst_bounds = image_meta(rgba, 310, 500)["bounds"]
        result = align_pair(rgba, rgba, src_bounds, dst_bounds, a, b, "face")
        self.assertEqual(result["alignmentMethod"], "face_mesh_weighted")
        np.testing.assert_allclose(transform_points(np.array(result["matrix"]), a.pose.face_points+[100, 200]),
                                   b.pose.face_points+[310, 500], atol=1e-3)
        np.testing.assert_array_equal(a.pose.points, original.points)
        np.testing.assert_array_equal(a.pose.mask, original.mask)

    def test_face_not_silently_body_fallback(self):
        a, b = person(), person()
        b.pose.face_points = None
        rgba = np.zeros((64, 64, 4), np.uint8)
        with self.assertRaises(AlignmentError):
            align_pair(rgba, rgba, image_meta(rgba)["bounds"], image_meta(rgba)["bounds"], a, b, "face")

    def test_separate_person_render_and_document_offset(self):
        rgba = np.full((64, 64, 4), 255, np.uint8)
        mask = np.zeros((64, 64), np.float32)
        mask[8:40, 9:25] = 1
        matrix = np.array([[1, 0, 50], [0, 1, 70], [0, 0, 1]], float)
        output, bounds = render_person(rgba, image_meta(rgba, 100, 200)["bounds"], mask, matrix,
                                       {"width": 512, "height": 512}, "nearest")
        y, x = np.nonzero(output[:, :, 3])
        self.assertEqual(int(x.min())+bounds["left"], 159)
        self.assertEqual(int(y.min())+bounds["top"], 278)
        self.assertEqual(len(x), 32*16)
        self.assertLess(output.shape[1], 64)

    def test_metadata_guards(self):
        image = np.zeros((64, 64, 4), np.uint8)
        for bounds in (None, {"left": float("nan"), "top": 0, "right": 64, "bottom": 64},
                       {"left": 65, "top": 0, "right": 64, "bottom": 64}):
            meta = image_meta(image)
            meta["bounds"] = bounds
            with self.assertRaises(ProtocolError):
                checked_image(meta, image.tobytes())


class FakeDetector:
    def detect(self, _image):
        return [person(1), person(2, 2)]


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.image = np.full((64, 64, 4), 255, np.uint8)
        self.meta = image_meta(self.image)
        self.time = 0
        self.app = MultiApplication(FakeDetector(), clock=lambda: self.time)

    def scan(self):
        return self.app.detect({"source": self.meta, "target": self.meta}, self.image.tobytes()*2)

    def test_session_ttl_and_eviction(self):
        first = self.scan()["session"]
        self.scan()
        with self.assertRaises(AlignmentError): self.app.get(first)
        current = next(iter(self.app.sessions))
        self.time = 1801
        with self.assertRaises(AlignmentError): self.app.get(current)

    def test_partial_failure_and_stale_job(self):
        scan = self.scan()
        with patch("server_multi.align_pair", side_effect=[AlignmentError("occluded"), {"matrix": np.eye(3).tolist()}]):
            result = self.app.align({"session": scan["session"], "strategy": "one-to-many",
                                     "pairs": [{"source": 1, "target": 1}, {"source": 1, "target": 2}]})
        self.assertFalse(result["results"][0]["ok"])
        job = result["results"][1]["job"]
        header = {"session": scan["session"], "job": job, "source": self.meta, "document": {"width": 128, "height": 128}}
        output_meta, output = self.app.render(header, self.image.tobytes())
        self.assertEqual(output_meta["byteLength"], len(output))
        self.app.sessions[scan["session"]]["jobs"].clear()
        with self.assertRaises(AlignmentError): self.app.render(header, self.image.tobytes())

    def test_http_binary_and_bad_json(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), MultiHandler)
        server.application = self.app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            body = encode_packet({"source": self.meta, "target": self.meta}, self.image.tobytes()*2)
            with urlopen(Request(base+"/multi/detect", data=body)) as response:
                scan = json.load(response)
            self.assertEqual(len(scan["source"]["people"]), 2)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(base+"/multi/align", data=b"[]"))
            self.assertEqual(error.exception.code, 422)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(base+"/align", data=b"{}"))
            self.assertEqual(error.exception.code, 404)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_invalid_person_count(self):
        for count in (1, 5, True, "2"):
            with self.assertRaises(ProtocolError):
                self.app.detect({"source": self.meta, "target": self.meta, "personCount": count}, self.image.tobytes()*2)

    def test_one_source_four_targets_only_one_selected(self):
        detector = FakeDetector()
        results = iter(([person(1)], [person(i) for i in range(1, 5)]))
        detector.detect = lambda image: next(results)
        self.app.detector = detector
        scan = self.scan()
        self.assertEqual(len(scan["source"]["people"]), 1)
        self.assertEqual(len(scan["target"]["people"]), 4)
        self.assertFalse(scan["countMismatch"])
        with patch("server_multi.align_pair", return_value={"matrix": np.eye(3).tolist(), "confidence": .95}) as align:
            output = self.app.align({"session": scan["session"], "strategy": "operator", "pairs": [{"source": 1, "target": 3}]})
        self.assertEqual(align.call_count, 1)
        self.assertEqual(len(output["results"]), 1)
        self.assertEqual(output["results"][0]["target"], 3)

    def test_mode_forwarded_and_low_confidence_flag(self):
        scan = self.scan()
        fit = {"matrix": np.eye(3).tolist(), "confidence": .51}
        with patch("server_multi.align_pair", return_value=fit) as align:
            result = self.app.align({"session": scan["session"], "strategy": "operator", "mode": "translation",
                                     "pairs": [{"source": 2, "target": 1}]})
        self.assertEqual(align.call_args.args[-1], "translation")
        self.assertTrue(result["results"][0]["lowConfidence"])
        self.assertEqual(result["results"][0]["source"], 2)


class FrozenSingleTests(unittest.TestCase):
    def test_single_files_unchanged(self):
        manifest = json.loads((ROOT / "multiperson" / "single-baseline.json").read_text())
        for name, expected in manifest.items():
            with self.subTest(file=name):
                # Normalize checkout line endings, without editing the original files.
                data = (ROOT / name.split("#")[0]).read_bytes().replace(b"\r\n", b"\n")
                if "#before-attachEvents" in name:
                    data = data.split(b"function attachEvents()")[0]
                self.assertEqual(hashlib.sha256(data).hexdigest(), expected)


if __name__ == "__main__":
    unittest.main()
