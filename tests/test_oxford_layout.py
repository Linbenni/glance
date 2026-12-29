# -*- coding: utf-8 -*-
"""用合成词条验证两个窗口使用的牛津排版。可选依赖为 Playwright 和本机 Edge。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from glance.dictionary.books import Entry
from glance.dictionary.resources import Resources
from glance.server import ResourceServer

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="使用 Windows 上的 Glance 和 Edge")

SAMPLE = """
<head><link rel="stylesheet" href="oalecd9.css"><script>throw Error()</script></head>
<top-g><h>sample</h><pos-g><pos onclick="unsafe()">verb</pos></pos-g>
<res-g><vp-gs><vpform>past</vpform><vp-g>sampled</vp-g></vp-gs></res-g></top-g>
<sn-gs><shcut-blk>section</shcut-blk><sn-blk><xhtml:ol start="1">
<def><xhtml:a href="d:item">item</xhtml:a><chn>项目</chn></def>
<x-gs><x-g-blk><rx-g resource="recx"><x-wr><x>One test sentence.<chn>测试例句。</chn></x></x-wr>
<a href="sound://demo__gbs_1.mp3"><audio-gbs-liju>play</audio-gbs-liju></a>
<a href="sound://demo__uss_1.mp3"><audio-uss-liju>play</audio-uss-liju></a>
</rx-g></x-g-blk></x-gs></xhtml:ol></sn-blk></sn-gs>
"""


@pytest.fixture
def example(tmp_path):
    from glance.app import App

    path = str(tmp_path / "book.mdx")
    resources = Resources(path)
    book = SimpleNamespace(id="demo", resources=lambda: resources)
    engine = SimpleNamespace(book=lambda p: book, book_by_id=lambda key: book)
    server = ResourceServer(Path(__file__).resolve().parents[1] / "ui", tmp_path, lambda: engine)
    app = SimpleNamespace(engine=engine, server=server)
    (tmp_path / "oalecd9.css").write_text("body {line-height:1.5} vp-gs {display:none}", encoding="utf-8")
    try:
        yield server, App.entries_payload(app, [
            Entry("sample", "sample", SAMPLE, path),
            Entry("other", "other", "<div>ordinary entry</div>", path),
        ])
    finally:
        server.close()


def test_oxford_preserves_structure(example):
    server, (oxford, other) = example
    assert oxford["oxford_css"] == server.res_url("demo", "oalecd9.css")
    assert oxford["clear"] == "" and "<x-g-blk>" in oxford["html"]
    assert "onclick" not in oxford["html"] and "script" not in oxford["html"]
    assert not other["oxford_css"] and "ordinary entry" in other["clear"]


def test_oxford_webview_layout(example):
    playwright = pytest.importorskip("playwright.sync_api")
    server, (entry, other) = example
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        for name, width in (("lookup", 960), ("float", 400)):
            page.set_viewport_size({"width": width, "height": 680})
            page.goto(server.page(name))
            page.evaluate("""entry => {
                window.pywebview = {api: {float_resize() {}}};
                WW.setPrefs({entry_style: "clear", font_scale: 1.4});
                const host = document.querySelector("#richHost") || document.querySelector("#body");
                host.closest("#rich")?.classList.remove("hidden");
                WW.entry(host, entry, {word: w => {window.chosen = w}});
                window.host = host;
            }""", entry)
            page.wait_for_function("() => Array.from(host.shadowRoot.querySelectorAll('link')).every(l => l.sheet)")
            assert page.locator(".ox-clear").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
            assert page.locator("x chn").evaluate("e => e.getBoundingClientRect().top > e.parentNode.getBoundingClientRect().top")
            assert page.locator("x .ox-clips [data-sound]").count() == 2
            assert not page.locator("vp-gs").is_visible()
            page.locator("pos").click()
            assert page.locator("vp-gs").is_visible()
            page.locator("pos").press("Enter")
            assert not page.locator("vp-gs").is_visible()
            page.locator("[data-entry]").click()
            assert page.evaluate("window.chosen") == "item"
            page.evaluate("e => { WW.setPrefs({entry_style:'original'}); WW.entry(host,e); }", entry)
            assert page.locator(".ox9:not(.ox-clear)").count() == 1
            page.evaluate("e => { WW.setPrefs({entry_style:'clear'}); WW.entry(host,e); }", other)
            assert page.locator(".cl").inner_text() == "ordinary entry"
        browser.close()
    assert not errors


def test_lookup_caption_and_book_labels(example):
    playwright = pytest.importorskip("playwright.sync_api")
    server, _ = example
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        page.goto(server.page("lookup"))
        assert page.evaluate("""() => {
            const entries = [{name: "牛津测试_V2.3.2版", head: "set"},
                             {name: "牛津测试_V2.3.2版", head: "sett"},
                             {name: "牛津测试_V3.1.2版", head: "set"},
                             {name: "Sample", head: "a"}, {name: "Sample", head: "a"}];
            return entries.map((_, i) => WW.bookLabel(entries, i));
        }""") == ["牛津 2.3.2 · set", "牛津 2.3.2 · sett", "牛津 3.1.2", "Sample · a 1", "Sample · a 2"]
        for width in (485, 780, 1270):
            page.set_viewport_size({"width": width, "height": 680})
            assert page.locator("#caption #tools button").count() == 4
            assert page.evaluate("""() => {
                const rect = q => document.querySelector(q).getBoundingClientRect();
                const tools = rect("#tools"), controls = rect(".window-buttons");
                return tools.left >= rect(".brand").right && tools.right <= controls.left
                    && tools.bottom <= rect("header").top && controls.right <= innerWidth;
            }""")
        browser.close()
