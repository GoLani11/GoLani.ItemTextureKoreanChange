"""Scoped, read-only support for Unity 6 inline type trees in UnityPy 1.25.0."""

import struct
from collections.abc import Iterator
from contextlib import contextmanager
from threading import RLock
from unittest.mock import patch

from UnityPy.helpers.TypeTreeNode import TypeTreeNode
from UnityPy.streams import EndianBinaryReader

_parse_blob = TypeTreeNode.parse_blob
_lock = RLock()


def parse_inline_tree(reader: EndianBinaryReader, version: int) -> TypeTreeNode:
    if version != 23:
        return _parse_blob(reader, version)

    # SerializedType has already consumed old_type_hash. The second 128-bit
    # hash precedes a length-prefixed inline tree including magic and version.
    header = struct.Struct(reader.endian + "16sI4sI")
    raw = reader.read(header.size)
    if len(raw) != header.size:
        raise ValueError("Truncated v23 type tree header")
    _, size, magic, tree_version = header.unpack(raw)
    end = reader.Position + size - 8
    if magic != b"mhtt" or tree_version != 23 or size < 16 or end > reader.Length:
        raise ValueError(f"Invalid v23 inline tree {magic!r}, version {tree_version}, size {size}")

    # Bound the legacy parser to this tree, leaving type dependencies unread.
    blob = reader.read(size - 8)
    count, strings = struct.unpack_from(reader.endian + "II", blob)
    if not count or 8 + count * 32 + strings != len(blob):
        raise ValueError("Invalid v23 node or string buffer length")
    return _parse_blob(EndianBinaryReader(blob, reader.endian), tree_version)


@contextmanager
def unity6_reader() -> Iterator[None]:
    """Bracket synchronous bundle loading. Restore UnityPy even on failure."""
    with _lock, patch.object(TypeTreeNode, "parse_blob", staticmethod(parse_inline_tree)):
        yield
