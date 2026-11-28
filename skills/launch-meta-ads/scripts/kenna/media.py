"""Validate selected JPEG and PNG ad images from attachments or local files."""
import base64
import binascii
import os
from pathlib import Path, PurePath
import stat
import struct

MAX_IMAGE_BYTES = 30_000_000
MAX_IMAGE_BASE64 = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png(data):
    if not (data.startswith(PNG_SIGNATURE) and len(data) >= 57):
        return False
    offset = len(PNG_SIGNATURE)
    has_pixels = False
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        next_offset = offset + 12 + size
        if next_offset > len(data):
            return False
        if offset == 8:
            if kind != b"IHDR" or size != 13 or 0 in struct.unpack_from(">II", data, offset + 8):
                return False
        if kind == b"IDAT" and size:
            has_pixels = True
        if kind == b"IEND":
            return size == 0 and next_offset == len(data) and has_pixels
        offset = next_offset
    return False


def _jpeg(data):
    if not (data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9")):
        return False
    pos = 2
    has_dimensions = False
    while pos + 4 <= len(data) and data[pos] == 255:
        pos += 1
        while pos < len(data) and data[pos] == 255:  # Padding between segments
            pos += 1
        if pos + 3 > len(data):
            return False
        marker = data[pos]
        length = int.from_bytes(data[pos + 1:pos + 3], "big")
        if length < 2 or pos + 1 + length > len(data):
            return False
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if length < 8:
                return False
            has_dimensions = 0 not in struct.unpack_from(">HH", data, pos + 4)
        if marker == 0xDA:
            return has_dimensions and pos + 1 + length < len(data) - 2
        pos += 1 + length
    return False


def _image_suffix(filename):
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 180 or not filename.isprintable()
            or filename != filename.strip() or filename.startswith(".") or any(c in '/\\:*?"<>|' for c in filename)):
        raise ValueError("Use a plain image filename without a path or control characters.")
    suffix = PurePath(filename).suffix.lower()
    if suffix not in (".jpg", ".jpeg", ".png"):
        raise ValueError("Use a .jpg, .jpeg or .png filename.")
    return suffix


def _validate_image(suffix, data):
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Images must be 30 MB or smaller.")
    if not (_png(data) if suffix == ".png" else _jpeg(data)):
        raise ValueError("Image headers do not match the supplied PNG/JPEG filename, or the file is incomplete.")
    return data


def read_image_file(path):
    path = Path(path).expanduser()
    suffix = _image_suffix(path.name)
    # Nonblocking open allows an accidental pipe selection to be rejected by fstat.
    with open(path, "rb", opener=lambda name, flags: os.open(name, flags | getattr(os, "O_NONBLOCK", 0))) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Select a regular JPEG or PNG file.")
        if info.st_size > MAX_IMAGE_BYTES:
            raise ValueError("Images must be 30 MB or smaller.")
        data = stream.read(info.st_size + 1)
        if len(data) != info.st_size:
            raise ValueError("The selected image changed while reading. Select the finished file again.")
    return path.name, _validate_image(suffix, data)


def image_bytes(filename, image_base64):
    suffix = _image_suffix(filename)
    if not isinstance(image_base64, str) or not image_base64:
        raise ValueError("Supply the attachment's standard base64 data.")
    if len(image_base64) > MAX_IMAGE_BASE64:
        raise ValueError("Images must be 30 MB or smaller.")
    try:
        data = base64.b64decode(image_base64, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Invalid base64 image data.") from None
    return _validate_image(suffix, data)
