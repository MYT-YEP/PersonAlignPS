from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
import unittest


SERVICE_DIR = Path(__file__).resolve().parents[1] / "service"
sys.path.insert(0, str(SERVICE_DIR))

from protocol import ProtocolError, decode_packet, encode_packet  # noqa: E402


class ProtocolTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        packet = encode_packet({"name": "人物", "value": 3}, b"\x01\x02")
        header, payload = decode_packet(packet)
        self.assertEqual(header["name"], "人物")
        self.assertEqual(header["value"], 3)
        self.assertEqual(payload, b"\x01\x02")

    def test_rejects_truncated_header(self) -> None:
        body = json.dumps({"ok": True}).encode("utf-8")
        packet = struct.pack("<I", len(body) + 10) + body
        with self.assertRaises(ProtocolError):
            decode_packet(packet)


if __name__ == "__main__":
    unittest.main()
