"""MDict 单次建块目录。按需读取和后台全文预载使用同一张位置表。"""
from __future__ import annotations

import bisect
import mmap
import os
import struct
import threading
import zlib
from collections import OrderedDict
from functools import lru_cache

MIB = 1024 ** 2


@lru_cache(maxsize=2)
def indexed_reader(reader):
    """沿用 mdict-utils 读取文件，词头分隔符用内置字节查找，避免逐字符切片。"""
    if not hasattr(reader, "_split_key_block"):
        return reader

    class Indexed(reader):
        def _split_key_block(self, block):
            encoding = self._encoding
            width = 2 if encoding == "UTF-16" else 1
            delimiter = b"\0" * width
            number = struct.Struct(self._number_format)
            pos, keys = 0, []
            while pos < len(block):
                offset = number.unpack_from(block, pos)[0]
                start = pos + number.size
                end = block.find(delimiter, start)
                # 英文 UTF-16LE 的高字节通常也是零，必须从码元边界判断结束。
                while width == 2 and end >= 0 and (end - start) % 2:
                    end = block.find(delimiter, end + 1)
                if end < 0:
                    raise ValueError("词头块缺少结束标记")
                key = block[start:end]
                if encoding != "UTF-8" or not key.isascii():
                    key = key.decode(encoding, errors="ignore").encode("utf-8")
                keys.append((offset, key.strip()))
                pos = end + width
            return keys

    return Indexed


class ByteCache:
    """按字节和条数双重限制的 LRU，I/O 和解析都在锁外。"""

    def __init__(self, budget, count):
        self.budget = budget
        self.count = count
        self.size = 0
        self.items = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key][0]

    def put(self, key, data, size):
        if size > self.budget:
            return
        with self.lock:
            if key in self.items:
                self.size -= self.items.pop(key)[1]
            self.items[key] = data, size
            self.size += size
            while self.size > self.budget or len(self.items) > self.count:
                self.size -= self.items.popitem(last=False)[1][1]

    def clear(self):
        with self.lock:
            self.items.clear()
            self.size = 0


class RecordBlocks:
    @classmethod
    def optional(cls, md, resource=False):
        # mdict-utils 不同版本的内部布局有差异，无法识别时保留原读取路径。
        try:
            return cls(md, resource)
        except (AttributeError, OSError, ValueError, TypeError, IndexError, struct.error, OverflowError):
            return None

    def __init__(self, md, resource=False):
        self.md = md
        self.starts = []
        self.blocks = []
        self.total = 0
        self.loaded = None
        self.cache = ByteCache((6 if resource else 16) * MIB, 256)
        with open(md._fname, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            f.seek(md._record_block_offset)
            if md._version < 3:
                n, count, info_size, data_size = (md._read_number(f) for _ in range(4))
                if (count != len(md._key_list) or info_size != 2 * md._number_width * n
                        or f.tell() + info_size + data_size > size or md._number_width not in (4, 8)):
                    raise ValueError("词典块目录异常")
                data = f.read(info_size)
                pos = f.tell()
                for compressed, raw in struct.iter_unpack(">II" if md._number_width == 4 else ">QQ", data):
                    self._add(pos, compressed, raw, size)
                    pos += compressed
                if pos != f.tell() + data_size:
                    raise ValueError("词典长度异常")
            else:
                n = md._read_int32(f)
                md._read_number(f)
                for _ in range(n):
                    raw, compressed = md._read_int32(f), md._read_int32(f)
                    self._add(f.tell(), compressed, raw, size)
                    f.seek(compressed, 1)
        if not self.blocks or (md._key_list and md._key_list[-1][0] > self.total):
            raise ValueError("词典偏移异常")

    def _add(self, pos, compressed, raw, size):
        if compressed < 8 or pos + compressed > size or raw < 0:
            raise ValueError("词典块大小异常")
        self.starts.append(self.total)
        self.blocks.append((pos, compressed, raw))
        self.total += raw

    def _decode(self, buf, length):
        if self.md._version < 3 and buf[:4] in (b"\x02\0\0\0", b"\0\0\0\0"):
            if buf[0] == 2:
                dec = zlib.decompressobj()
                try:
                    data = dec.decompress(buf[8:], length + 1)
                except zlib.error as exc:
                    raise ValueError("压缩块损坏") from exc
                if not dec.eof:
                    raise ValueError("压缩块不完整")
            else:
                data = buf[8:]
            if zlib.adler32(data) != int.from_bytes(buf[4:8], "big"):
                raise ValueError("词典块校验失败")
        else:
            data = self.md._decode_block(buf, length)
        if len(data) != length:
            raise ValueError("词典块长度不一致")
        return data

    def preload(self, cancelled=lambda: False):
        """完整校验后才发布，不让取词线程等预载，也不持有源文件句柄。"""
        if self.loaded is not None:
            return True
        chunks = []
        with open(self.md._fname, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as view:
            for pos, size, raw in self.blocks:
                if cancelled():
                    return False
                chunks.append(self._decode(view[pos:pos + size], raw))
        self.loaded = tuple(chunks)
        self.cache.clear()
        return True

    def _block(self, index):
        if self.loaded is not None:
            return self.loaded[index]
        data = self.cache.get(index)
        if data is None:
            pos, size, raw = self.blocks[index]
            with open(self.md._fname, "rb") as f:
                f.seek(pos)
                data = self._decode(f.read(size), raw)
            if self.loaded is None:
                self.cache.put(index, data, len(data))
        return data

    def record(self, index):
        keys = self.md._key_list
        start = keys[index][0]
        end = keys[index + 1][0] if index + 1 < len(keys) else self.total
        block = bisect.bisect_right(self.starts, start) - 1
        if block < 0 or end < start or end > self.total:
            raise ValueError("无效的词条位置")
        base = self.starts[block]
        data = self._block(block)
        if end <= base + len(data):
            return data[start - base:end - base]
        # 个别词典把长条目拆到相邻块中。
        parts = [data[start - base:]]
        while block + 1 < len(self.blocks) and self.starts[block + 1] < end:
            block += 1
            parts.append(self._block(block)[:end - self.starts[block]])
        return b"".join(parts)
