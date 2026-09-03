"""Original output must preserve the input, never apply a detection mask."""
import unittest
from unittest.mock import patch

import numpy as np

from test_multi import image_meta, FakeDetector
from engine import AlignmentError, render_original
from alignment import warp_rgba
from protocol import ProtocolError
from server_multi import MultiApplication


class OutputModeTests(unittest.TestCase):
    def setUp(self):
        self.image = np.full((64, 64, 4), [17, 81, 203, 255], dtype=np.uint8)
        self.image[2:7, 5:13] = [194, 26, 39, 128]
        self.meta = image_meta(self.image, 20, 30)
        self.document = {"width": 256, "height": 256}
        self.matrix = np.array([[1, 0, 50], [0, 1, 60], [0, 0, 1]], float)
        self.app = MultiApplication(FakeDetector())
        scan = self.app.detect({"source": self.meta, "target": self.meta, "personCount": 2}, self.image.tobytes()*2)
        self.session = scan["session"]
        self.app.sessions[self.session]["jobs"]["test"] = {"pair": {"source": 1, "target": 2}, "matrix": self.matrix.tolist()}
        # Only the central body is inside the detection mask; background is real input.
        mask = self.app.sessions[self.session]["sourcePeople"][0].pose.mask
        mask[:] = 0
        mask[16:48, 16:48] = 1
        self.header = {"session": self.session, "job": "test", "source": self.meta,
                       "document": self.document, "interpolation": "nearest"}

    def test_original_is_default_and_never_uses_mask(self):
        original = self.image.copy()
        with patch("server_multi.render_person", side_effect=AssertionError("Cutout must not run")):
            header, payload = self.app.render(self.header, self.image.tobytes())
        expected, bounds = warp_rgba(self.image, self.matrix, self.meta["bounds"], self.document, "nearest")
        self.assertEqual(header["outputMode"], "original")
        self.assertEqual(header["bounds"], bounds)
        self.assertEqual(payload, expected.tobytes())
        np.testing.assert_array_equal(self.image, original)

    def test_cutout_is_explicit_and_removes_background(self):
        header, payload = self.app.render({**self.header, "outputMode": "cutout"}, self.image.tobytes())
        output = np.frombuffer(payload, np.uint8).reshape(header["height"], header["width"], 4)
        self.assertEqual(header["outputMode"], "cutout")
        self.assertEqual(np.count_nonzero(output[:, :, 3]), 32*32)
        header, payload = self.app.render({**self.header, "outputMode": "original"}, self.image.tobytes())
        self.assertEqual(np.count_nonzero(np.frombuffer(payload, np.uint8)[3::4]), 64*64)

    def test_identity_preserves_rgb_and_original_alpha(self):
        output, bounds = render_original(self.image, image_meta(self.image)["bounds"], np.eye(3),
                                         {"width": 64, "height": 64}, "nearest")
        np.testing.assert_array_equal(output, self.image)
        self.assertEqual(bounds["left"], 0)

    def test_original_uses_single_warp_for_all_geometry(self):
        for matrix in (self.matrix, [[.8, -.1, 12], [.1, .8, 25], [0, 0, 1]],
                       [[1, .1, -40], [.03, .8, -20], [.0003, -.0002, 1]]):
            with self.subTest(matrix=matrix):
                result, bounds = render_original(self.image, self.meta["bounds"], matrix, self.document)
                expected, expected_bounds = warp_rgba(self.image, matrix, self.meta["bounds"], self.document)
                np.testing.assert_array_equal(result, expected)
                self.assertEqual(bounds, expected_bounds)

    def test_invalid_output_mode_fails_instead_of_cutting_out(self):
        for mode in (None, "wrong", [], True):
            with self.subTest(mode=mode), self.assertRaises(ProtocolError):
                self.app.render({**self.header, "outputMode": mode}, self.image.tobytes())

    def test_original_guards_dimensions_and_interpolation(self):
        for doc, bounds, interpolation in (({"width": 0, "height": 64}, self.meta["bounds"], "nearest"),
                (self.document, {"left": 0, "top": 0, "right": 32, "bottom": 32}, "nearest"),
                (self.document, self.meta["bounds"], "wrong")):
            with self.subTest(doc=doc), self.assertRaises(AlignmentError):
                render_original(self.image, bounds, self.matrix, doc, interpolation)

    def test_modes_share_same_job_and_transform(self):
        before = self.app.sessions[self.session]["jobs"]["test"]["matrix"]
        for mode in ("original", "cutout"):
            self.app.render({**self.header, "outputMode": mode}, self.image.tobytes())
        self.assertEqual(self.app.sessions[self.session]["jobs"]["test"]["matrix"], before)


if __name__ == "__main__":
    unittest.main()
