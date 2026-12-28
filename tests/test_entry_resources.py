# -*- coding: utf-8 -*-
"""词典原版样式、资源路径和不连续的分卷。"""
import os
from types import SimpleNamespace
from urllib.parse import urljoin
from urllib.request import urlopen

from mdict_utils import writer

from glance.dictionary.resources import Resources, ref_path, rewrite_html
from glance.server import ResourceServer


def test_head_styles_and_content():
    source = (
        '<head><title>hidden</title><meta charset="utf-8">'
        '<link rel="stylesheet" href="/theme.css" />'
        '<link rel="icon" href="cover.png"><link rel="stylesheet" href="javascript:bad">'
        '<script src="bad.js">bad()</script><template><link rel="stylesheet" href="bad.css"></template>'
        '<style onload="bad()">body {background:url(/tile.png)}</style></head>'
        '<input type="hidden"><embed src="bad"><h-g onclick="bad()">'
        '<xhtml:a href="d:abc%20def">ABC</xhtml:a><def>text</def></h-g>'
    )
    html, css = rewrite_html(source, lambda ref: "/r/book/" + ref_path(ref))
    assert css == ["/r/book/theme.css"]
    assert '<style>.ww-root {background:url("/r/book/tile.png")}</style>' in html
    assert '<h-g><xhtml:a data-entry="abc def" href="#">ABC</xhtml:a><def>text</def></h-g>' in html
    assert not any(s in html for s in ("bad", "hidden", "<head", "<input", "<script", "<embed"))


def test_custom_links_keep_dictionary_tags():
    source = (
        '<xhtml:a href="x:term">term</xhtml:a>'
        '<xhtml:a href="xi:phrase">phrase</xhtml:a>'
        '<xhtml:a href="xp:verb">verb</xhtml:a>'
        '<a href="sound://clip.mp3"><xhtml:a href="help:label">play</xhtml:a></a>'
        '<xhtml:a href="xid:123">note</xhtml:a>'
    )
    html, _ = rewrite_html(source, ref_path)
    assert html.count("data-entry=") == 3
    assert all(f'data-entry="{word}"' in html for word in ("term", "phrase", "verb"))
    assert 'data-sound="clip.mp3" href="#"><xhtml:a>play</xhtml:a></a>' in html
    assert "<xhtml:a>note</xhtml:a>" in html


def test_mdd_gaps_and_numeric_order(tmp_path):
    stem = "Vol.[v1]"
    second = ".2.MDD" if os.name == "nt" else ".2.mdd"
    for suffix, data in ((".10.mdd", b"ten"), (second, b"two"), (".mdd", b"main")):
        assets = tmp_path / suffix
        assets.mkdir()
        (assets / "icon.png").write_bytes(data * 512)
        if suffix == second:
            (assets / "clip.mp3").write_bytes(b"ID3" * 512)
        writer.pack(str(tmp_path / (stem + suffix)), writer.pack_mdd_file(str(assets)), is_mdd=True)
    (tmp_path / (stem + ".other.mdd")).touch()
    (tmp_path / "Vol.v1.1.mdd").touch()
    resources = Resources(str(tmp_path / (stem + ".mdx")))
    assert not resources.errors
    assert [p.name for p in resources._mdd_paths()] == [stem + s for s in (".mdd", second, ".10.mdd")]
    assert resources.get("icon.png") == b"main" * 512
    assert resources.get("clip.mp3") == b"ID3" * 512


def test_stylesheet_assets_stay_in_book(tmp_path):
    (tmp_path / "styles").mkdir()
    (tmp_path / "font").mkdir()
    (tmp_path / "styles" / "theme.css").write_text(
        "@font-face{src:url('/font/Regular Face.ttf')}"
        "body{background:url(./local.png)}"
        ".icon{background:url(../icon.png)}"
        ".logo{background:url(../../logo.png)}"
        ".small{background:url(data:image/png;base64,AA==)}",
        encoding="utf-8",
    )
    (tmp_path / "font" / "Regular Face.ttf").write_bytes(b"font")
    (tmp_path / "styles" / "local.png").write_bytes(b"local")
    resources = Resources(str(tmp_path / "sample.mdx"))
    book = SimpleNamespace(resources=lambda: resources)
    engine = SimpleNamespace(book_by_id=lambda bid: book if bid == "sample" else None)
    server = ResourceServer(tmp_path, tmp_path, lambda: engine)
    try:
        url = server.res_url("sample", "styles/theme.css")
        with urlopen(url, timeout=5) as r:
            css = r.read().decode()
        font = server.res_url("sample", "font/Regular%20Face.ttf")
        assert f'url("{font}")' in css
        assert ".ww-root{background:url(./local.png)}" in css
        assert server.res_url("sample", "icon.png") in css
        assert server.res_url("sample", "logo.png") in css
        assert "url(data:image/png;base64,AA==)" in css
        with urlopen(font, timeout=5) as r:
            assert r.read() == b"font"
        with urlopen(urljoin(url, "./local.png"), timeout=5) as r:
            assert r.read() == b"local"
    finally:
        server.close()
