"""Rust 批量纠错与牛津标签转换。缺少本机库时自动使用 Python 实现。"""
from __future__ import annotations

import ctypes
import os
from functools import lru_cache

from ..paths import RES
from .morph import edit_distance


@lru_cache(maxsize=1)
def _library():
    if os.name != "nt":
        return None
    try:
        lib = ctypes.CDLL(str(RES / "native" / "glance_native.dll"))
        score = lib.glance_score_v1
        size = ctypes.c_size_t
        score.argtypes = [ctypes.c_char_p, size, ctypes.c_char_p, size,
                          ctypes.POINTER(ctypes.c_ubyte), size, size, size]
        score.restype = ctypes.c_bool
        rewrite = lib.glance_oxford_v1
        rewrite.argtypes = [ctypes.c_char_p, size, ctypes.c_void_p, size]
        rewrite.restype = size
        return lib
    except (OSError, AttributeError):
        return None


def available() -> bool:
    return _library() is not None


def oxford_markup(body: str):
    """返回交替的已转换片段和需要通用解析器单独处理的起始标签。"""
    lib = _library()
    if not lib or len(body) > 8 * 1024 * 1024:
        return None
    data = body.encode("utf-8")
    out = ctypes.create_string_buffer(len(data) * 2 + 256)
    size = lib.glance_oxford_v1(data, len(data), out, len(out))
    if size:
        return out[:size].decode("utf-8").split("\0")


def matches(words: list[str], word: str, limit: int, cap: int | None = None):
    """生成 (原候选序号, 距离)，忽略相同词与太远的词。"""
    if not words:
        return
    cap = len(words) if cap is None else cap
    lib = _library()
    if lib and 0 <= limit <= 4 and 0 < len(word) <= 124:
        data = "\0".join(words).encode("utf-8")
        query = word.encode("utf-8")
        result = (ctypes.c_ubyte * len(words))()
        if lib.glance_score_v1(query, len(query), data, len(data), result, len(words), limit, cap):
            yield from ((i, d) for i, d in enumerate(result) if 0 < d <= limit)
            return
    scanned = 0
    for i, candidate in enumerate(words):
        if abs(len(candidate) - len(word)) > limit:
            continue
        if scanned >= cap:
            break
        scanned += 1
        d = edit_distance(candidate, word, limit)
        if 0 < d <= limit:
            yield i, d
