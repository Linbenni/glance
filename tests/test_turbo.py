"""全文预载、缓存边界、Rust 与后备读取路径的一致性。"""
import random
import struct
import zlib
from types import SimpleNamespace as NS
from urllib.request import ProxyHandler, build_opener
from urllib.error import HTTPError

import pytest

from glance.config import memory_budget
from glance.dictionary import native
from glance.dictionary.blocks import ByteCache, RecordBlocks, indexed_reader
from glance.dictionary.morph import edit_distance
from glance.dictionary.resources import _Rewriter, rewrite_html
from glance.server import ResourceServer


@pytest.mark.parametrize("encoding", ["UTF-8", "UTF-16", "GB18030"])
@pytest.mark.parametrize("code", [">I", ">Q"])
def test_indexed_reader_matches_original(encoding, code):
    from mdict_utils.base.readmdict import MDict
    reader = indexed_reader(MDict).__new__(indexed_reader(MDict))
    reader._encoding = encoding
    reader._number_format = code
    reader._number_width = struct.calcsize(code)
    charset = "UTF-16LE" if encoding == "UTF-16" else encoding
    data = b"".join(struct.pack(code, i) + (text + "\0").encode(charset)
                    for i, text in enumerate(["word", "abandon", "示例 alpha ", "汉字", "café"]))
    assert reader._split_key_block(data) == MDict._split_key_block(reader, data)
    with pytest.raises(ValueError):
        reader._split_key_block(data[:-1])


def test_cache_updates_count_and_bytes():
    cache = ByteCache(12, 2)
    cache.put("one", 1, 4)
    cache.put("two", 2, 4)
    assert cache.get("one") == 1
    cache.put("three", 3, 4)
    assert cache.get("two") is None
    cache.put("one", 10, 10)
    assert cache.get("three") is None and cache.size == 10
    cache.put("huge", 1, 15)
    assert cache.get("huge") is None and cache.size == 10
    cache.clear()
    assert not cache.items and not cache.size
    assert memory_budget({"memory_mode": "custom", "memory_mb": "90000"}) == 65536
    assert memory_budget({"memory_mode": "turbo"}) == 8192


@pytest.mark.parametrize("width", [4, 8])
def test_spanning_records_preload_cancel_and_checksum(tmp_path, width):
    content = [b"abcde", b"fghijk", b"lmno"]
    compressed = [b"\x02\0\0\0" + struct.pack(">I", zlib.adler32(raw)) + zlib.compress(raw) for raw in content]
    enc = lambda i: int(i).to_bytes(width, "big")
    table = b"".join(enc(len(c)) + enc(len(d)) for c, d in zip(compressed, content))
    header = enc(3) + enc(3) + enc(len(table)) + enc(sum(map(len, compressed)))
    path = tmp_path / "data.mdx"
    path.write_bytes(header + table + b"".join(compressed))
    md = NS(_version=2, _number_width=width, _fname=str(path), _record_block_offset=0,
            _read_number=lambda f: int.from_bytes(f.read(width), "big"),
            _key_list=[(0, b"a"), (1, b"b"), (13, b"c")])
    blocks = RecordBlocks(md)
    assert blocks.record(1) == b"bcdefghijklm"
    assert not blocks.preload(lambda: True) and blocks.loaded is None
    assert blocks.preload() and not blocks.cache.items
    data = bytearray(path.read_bytes())
    data[len(header) + len(table) + 4] ^= 1
    path.write_bytes(data)
    assert blocks.record(1) == b"bcdefghijklm" and blocks.record(2) == b"no"
    broken = RecordBlocks(md)
    with pytest.raises(ValueError, match="校验"):
        broken.preload()
    assert broken.loaded is None
    md._record_block_offset = len(data) + 20
    assert RecordBlocks.optional(md) is None


def test_unicode_candidate_batches_and_python_fallback(monkeypatch):
    rng = random.Random(42)
    letters = "éæiábc你🐏"
    choices = ["test", "tset", "ape", "testa", "", "a" * 510, "test"] + [
        "".join(rng.choices(letters, k=rng.randrange(12))) for _ in range(600)]
    for query in ("test", "á你", "🐏béi", "bc", "æ" * 124):
        for limit in (1, 2, 4):
            expected = [(i, d) for i, word in enumerate(choices)
                        if 0 < (d := edit_distance(word, query, limit)) <= limit]
            assert list(native.matches(choices, query, limit)) == expected
            fast = list(native.matches(choices, query, limit, 75))
            with monkeypatch.context() as m:
                m.setattr(native, "_library", lambda: None)
                assert list(native.matches(choices, query, limit, 75)) == fast


@pytest.mark.parametrize("fragment", [
    """<top-g><h>sample</h><pos onclick="foo()">noun</pos></top-g>
       <x-g-blk><x wd="I'm here"><xhtml:a href="x:I'm">I'm</xhtml:a> here<chn>我在</chn></x></x-g-blk>""",
    '<a href="sound://hello.mp3">audio</a><img src="p.png"><xhtml:a href="help:example">?</xhtml:a>',
    '<a href="entry://other#one">Other</a><a href="https://example.invalid/">Example</a>',
    '<audio name="one"></audio><br />Tom &amp; April&#33;',
    '<script>unsafe()</script><h onclick="unsafe()">sample</h>',
    '<div><style>div{color:red;}</style><iframe src="file://bad"></iframe>safe</div>',
    '<xhtml:a href="javascript:unsafe()">test</xhtml:a><img onerror="unsafe()" src="x.png">',
    '<h>cat\x00dog</h>',
])
def test_native_oxford_matches_standard_parser(fragment):
    url = lambda path: "/book/" + path
    raw = ('<head><link rel="stylesheet" type="text/css" href="oalecd9.css" />'
           '<script src="oalecd9.js"></script></head>' + fragment)
    python = _Rewriter(url)
    python.feed(raw)
    python.close()
    html, styles = rewrite_html(raw, url)
    assert html == "".join(python.out) and "unsafe()" not in html
    assert styles == ["/book/oalecd9.css"]
    if native.available() and fragment.startswith("<top-g>"):
        assert native.oxford_markup(fragment)


def test_long_entry_route_private_and_expiring(tmp_path):
    server = ResourceServer(tmp_path, tmp_path, lambda: None)
    get = build_opener(ProxyHandler({})).open
    calls = []

    def lookup(word, generation, index):
        calls.append((word, generation, index))
        return {"html": "查询结果"}

    try:
        url = server.entry_url(lookup, "sampleword", "generation", 1)
        assert "sampleword" not in url and "generation" not in url
        with get(url, timeout=3) as resp:
            assert resp.headers["Cache-Control"] == "no-store"
            assert resp.headers.get_content_type() == "application/json"
            assert "查询结果" in resp.read().decode()
        server._entries.clear()
        for wrong in (url, url.replace(server.token, "wrong")):
            with pytest.raises(HTTPError) as err:
                get(wrong, timeout=3)
            assert err.value.code == 404
        assert calls == [("sampleword", "generation", 1)]
    finally:
        server.close()
