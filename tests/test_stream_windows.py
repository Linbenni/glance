"""在隔离的本机浏览器里检查翻译窗口和浮窗的中间状态。"""
from pathlib import Path
import sys

import pytest

from glance.server import ResourceServer

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="使用本机 Edge")


def test_stream_windows(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    server = ResourceServer(Path(__file__).resolve().parents[1] / "ui", tmp_path, lambda: None)
    errors = []
    try:
        with pw.sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 620, "height": 480})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script("""window.requests = [];
                window.pywebview={api:{ready:async()=>({}),float_resize:async()=>{},
                retranslate_text:async(...a)=>window.requests.push(a)}};""")
            page.goto(server.page("translate"))
            raw = "On the way home, we\nsaw our friends."
            text = raw.replace("\n", " ")
            data = {"requestId": 15, "original": text, "loading": True, "online": True,
                    "raw": raw, "cleaned": text}
            page.evaluate("d=>WW.render(d)", data)
            page.evaluate("""WW.progress({requestId:15,text:'回家路上',source:'OpenAI',first:0.3});
                WW.setWords({requestId:15,words:[{word:'friends',brief:'朋友'}]})""")
            assert page.locator("#dst").inner_text() == "回家路上"
            assert page.locator("#copyBtn").is_disabled()
            page.click("#raw")
            assert page.locator("#src").input_value() == raw
            assert page.locator("#dirty").is_visible()
            page.evaluate("d=>WW.render(d)", {**data, "translated": "回家路上，我们遇到了朋友。",
                          "loading": False, "source": "OpenAI", "elapsed": 1.1, "first": 0.3})
            assert page.locator("#src").input_value() == raw
            assert page.locator("#words .w").inner_text() == "friends"
            page.evaluate("""WW.progress({requestId:15,text:'迟到的部分'});
                WW.render({requestId:14,original:'stale',translated:'已过期'})""")
            assert page.locator("#dst").inner_text() == "回家路上，我们遇到了朋友。"
            assert not page.evaluate("window.requests")
            page.screenshot(path=tmp_path / "translate.png")
            page.click("#goBtn")
            assert page.evaluate("window.requests") == [[raw, raw, text]]
            page.evaluate("d=>WW.render(d)", {**data, "requestId": 16, "original": raw})
            page.click("#tidy")
            assert page.locator("#src").input_value() == text
            page.evaluate("WW.providerChanged(16)")
            assert "设置已更改" in page.locator("#dst").inner_text()
            page.goto(server.page("float"))
            page.evaluate("""WW.render({query:'word',captureId:42,online:{loading:true}});
                WW.wordProgress({captureId:42,text:'第一段'});
                WW.wordProgress({captureId:41,text:'旧请求'})""")
            assert page.locator(".online").inner_text() == "第一段"
            page.evaluate("""WW.render({query:'word',captureId:42,online:{text:'最终译文'}});
                WW.wordProgress({captureId:42,text:'旧请求'})""")
            assert page.locator(".online").inner_text() == "最终译文"
            assert not errors
            browser.close()
    finally:
        server.close()
