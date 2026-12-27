"""Take one very large weight table out of an ONNX file without loading the file.

An ONNX file is a protobuf message, and reading it whole needs several times its size in memory.
This finds the largest table by walking the field headers, so a converter can work on a copy with a
small stand-in while the table itself is read in slices. It moves bytes only; it does no arithmetic.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator, List, Tuple

import numpy as np

GRAPH, INITIALIZER = 7, 5                       # ModelProto.graph, GraphProto.initializer
DIMS, DATA_TYPE, NAME, RAW_DATA = 1, 2, 8, 9    # TensorProto
FLOAT = 1
_COPY = 1024 * 1024


@dataclass
class BigTensor:
    name: str
    dims: Tuple[int, ...]
    offset: int                                 # of the numbers in the file

    def slices(self, path: Path, rows: int = 4096) -> Iterator[np.ndarray]:
        table = np.memmap(path, dtype="<f4", mode="r", offset=self.offset, shape=self.dims)
        for start in range(0, self.dims[0], rows):
            yield np.array(table[start:start + rows])


@dataclass
class _Field:
    number: int
    start: int                                  # of the field, with its header
    data: int
    end: int


def replace_largest(source: Path, target: Path, stand_in) -> BigTensor:
    """Copy ``source``, with its largest float table replaced by the smaller array ``stand_in(table)``."""
    from onnx import numpy_helper
    with open(source, "rb") as stream:
        graph = next((f for f in _fields(stream, 0, os.path.getsize(source)) if f.number == GRAPH), None)
        if graph is None:
            raise ValueError("The file holds no model.")
        tables = [f for f in _fields(stream, graph.data, graph.end) if f.number == INITIALIZER]
        largest = max(tables, key=lambda f: f.end - f.data)
        tensor = _describe(stream, largest)
        small = _message(INITIALIZER, numpy_helper.from_array(stand_in(tensor), tensor.name).SerializeToString())
        length = (graph.end - graph.data) - (largest.end - largest.start) + len(small)
        with open(target, "wb") as out:
            _copy(stream, out, 0, graph.start)
            out.write(_varint(GRAPH << 3 | 2) + _varint(length))
            _copy(stream, out, graph.data, largest.start)
            out.write(small)
            _copy(stream, out, largest.end, os.path.getsize(source))
    return tensor


def _describe(stream: BinaryIO, field: _Field) -> BigTensor:
    name, dims, kind, data = "", [], 0, None
    for part in _fields(stream, field.data, field.end):
        stream.seek(part.data)
        if part.number == NAME:
            name = stream.read(part.end - part.data).decode("utf-8")
        elif part.number == DATA_TYPE:
            kind = _read_varint(stream)
        elif part.number == DIMS:
            while stream.tell() < part.end:
                dims.append(_read_varint(stream))
        elif part.number == RAW_DATA:
            data = part
    if data is None or kind != FLOAT or data.end - data.data != 4 * int(np.prod(dims)):
        raise ValueError("The largest table of the model is not stored as plain numbers.")
    return BigTensor(name, tuple(dims), data.data)


def _fields(stream: BinaryIO, start: int, end: int) -> List[_Field]:
    found, position = [], start
    while position < end:
        stream.seek(position)
        key = _read_varint(stream)
        data = stream.tell()
        if key & 7 == 0:
            _read_varint(stream)
            stop = stream.tell()
        elif key & 7 == 2:
            length = _read_varint(stream)
            data = stream.tell()
            stop = data + length
        elif key & 7 in (1, 5):
            stop = data + (8 if key & 7 == 1 else 4)
        else:
            raise ValueError("The model file is damaged.")
        if stop > end:
            raise ValueError("The model file is damaged.")
        found.append(_Field(key >> 3, position, data, stop))
        position = stop
    return found


def _read_varint(stream: BinaryIO) -> int:
    value = shift = 0
    while True:
        byte = stream.read(1)
        if not byte or shift > 63:
            raise ValueError("The model file is damaged.")
        value |= (byte[0] & 0x7F) << shift
        if byte[0] < 0x80:
            return value
        shift += 7


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    return bytes(out + bytes([value]))


def _message(number: int, body: bytes) -> bytes:
    return _varint(number << 3 | 2) + _varint(len(body)) + body


def _copy(stream: BinaryIO, out: BinaryIO, start: int, end: int) -> None:
    stream.seek(start)
    left = end - start
    while left > 0:
        block = stream.read(min(_COPY, left))
        if not block:
            raise ValueError("The model file is damaged.")
        out.write(block)
        left -= len(block)
