"""Small binary protocol shared by the UXP panel and local service."""

from __future__ import annotations

import json
import struct
from typing import Any


HEADER_SIZE = 4
MAX_HEADER_BYTES = 1024 * 1024


class ProtocolError(ValueError):
    pass


def encode_packet(header: dict[str, Any], payload: bytes = b"") -> bytes:
    encoded = json.dumps(
        header, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    if len(encoded) > MAX_HEADER_BYTES:
        raise ProtocolError("Packet header is too large")
    return struct.pack("<I", len(encoded)) + encoded + payload


def decode_packet(packet: bytes) -> tuple[dict[str, Any], bytes]:
    if len(packet) < HEADER_SIZE:
        raise ProtocolError("Packet is missing its header length")

    (header_length,) = struct.unpack_from("<I", packet, 0)
    if header_length <= 0 or header_length > MAX_HEADER_BYTES:
        raise ProtocolError("Packet header length is invalid")

    header_end = HEADER_SIZE + header_length
    if header_end > len(packet):
        raise ProtocolError("Packet header is truncated")

    try:
        header = json.loads(packet[HEADER_SIZE:header_end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Packet header is not valid UTF-8 JSON") from exc

    if not isinstance(header, dict):
        raise ProtocolError("Packet header must be a JSON object")

    return header, packet[header_end:]


def require_image_meta(meta: Any, payload_length: int) -> dict[str, Any]:
    if not isinstance(meta, dict):
        raise ProtocolError("Image metadata must be an object")

    for key in ("width", "height", "components", "byteLength"):
        if not isinstance(meta.get(key), int) or meta[key] <= 0:
            raise ProtocolError(f"Image metadata field '{key}' is invalid")

    expected = meta["width"] * meta["height"] * meta["components"]
    if meta["byteLength"] != expected:
        raise ProtocolError("Image byte length does not match its dimensions")
    if meta["byteLength"] > payload_length:
        raise ProtocolError("Image payload is truncated")

    bounds = meta.get("bounds")
    if bounds is not None:
        if not isinstance(bounds, dict):
            raise ProtocolError("Image bounds must be an object")
        for key in ("left", "top", "right", "bottom"):
            if not isinstance(bounds.get(key), (int, float)):
                raise ProtocolError(f"Image bound '{key}' is invalid")

    return meta
