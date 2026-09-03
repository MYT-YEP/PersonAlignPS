"""Crop artefacts must not take ownership of real people's pixels."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import independent_proposals


def candidate(mask):
    return np.zeros((33, 2)), np.ones(33), mask.astype(np.float32)


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.left = np.zeros((100, 100), bool)
        self.left[10:90, 5:45] = True
        self.right = np.fliplr(self.left)
        self.mesh = (np.zeros((20, 2)), np.ones(20), list(range(20)))

    def test_merged_body_without_face_is_removed(self):
        fake = self.left | self.right
        candidates, meshes = independent_proposals(
            [candidate(fake), candidate(self.left), candidate(self.right)], [None, self.mesh, self.mesh])
        self.assertEqual(len(candidates), 2)
        self.assertTrue(all(mesh is not None for mesh in meshes))

    def test_separate_faceless_person_is_kept(self):
        candidates, meshes = independent_proposals(
            [candidate(self.left), candidate(self.right)], [self.mesh, None])
        self.assertEqual(len(candidates), 2)
        self.assertIsNone(meshes[1])

    def test_overlapping_confirmed_faces_are_both_kept(self):
        candidates, _ = independent_proposals(
            [candidate(self.left), candidate(self.left)], [self.mesh, self.mesh])
        self.assertEqual(len(candidates), 2)

    def test_no_faces_preserves_body_fallback(self):
        candidates, _ = independent_proposals(
            [candidate(self.left), candidate(self.right)], [None, None])
        self.assertEqual(len(candidates), 2)

    def test_partial_overlap_does_not_remove_body(self):
        offset = np.roll(self.left, 20, axis=1)
        candidates, _ = independent_proposals(
            [candidate(self.left), candidate(offset)], [self.mesh, None])
        self.assertEqual(len(candidates), 2)


if __name__ == "__main__":
    unittest.main()
