"""选区恢复和翻译推送顺序。"""
import sys
import threading
from types import SimpleNamespace as NS

import pytest

from glance.selection import clean_selection


def test_wrapped_dialogue_and_clipboard_fallback():
    selection = ("Everyone from the office will be invited, and we\r\n"
                 "can share some food and music. While the band plays,\r\n"
                 "sipping tea is a pleasure.")
    cleaned = selection.replace("\r\n", " ")
    assert clean_selection(selection) == cleaned
    raw = "Linda:    " + selection + "\nMax: I'll bring a cake."
    assert clean_selection(raw, pdf=True) == "Linda:    " + cleaned + "\nMax: I'll bring a cake."


@pytest.mark.parametrize("text", [
    "The clear light of morning\n\nwas already fading.",
    "Linda: Would you like to join us\nMax: Of course!",
    "1. First question about the example\n2. Next question",
    "• Make sure to write the first heading\n• Explain it",
    "Name\tScore\nAnn\t12\nBen\t42",
    "Product   Number   Price\napple     4        12",
    "Here Is A Long Title\nfollowed by a paragraph",
    "A line of verse\nanother verse\nand one more",
    "这是一段中文文字\n下一段文字",
    "We've already reached the end.\nAnother paragraph starts.",
    "def hello_world(what_to_say):\n    print(what_to_say)",
    "~~~\nsome very long comment in a block\nwith more text\n~~~",
    "https://example.invalid/test?a=b\nhere is what I mean",
])
def test_semantic_line_breaks(text):
    assert clean_selection(text) == text


def test_broken_words_checked_against_local_dictionary():
    known = {"dictionary", "well-known", "re-sign", "resign"}.__contains__
    assert clean_selection("dic-\ntionary", known=known) == "dictionary"
    assert clean_selection("new well-\nknown term", known=known) == "new well-known term"
    assert clean_selection("re-\nsign", known=known) == "re-sign"
    assert clean_selection("some un-\nlisted word") == "some un-listed word"
    assert clean_selection("inter\u00ad\nnational") == "international"


def test_layout_is_only_a_hint_if_rows_match():
    raw = "We made a plan\nfor the whole family."
    assert clean_selection(raw) == raw
    assert clean_selection(raw, rects=[[0, 2, 120, 16], [0, 22, 90, 16]]) == raw.replace("\n", " ")
    assert clean_selection(raw, pdf=True, rects=[[0, 2, 120, 16], [0, 132, 90, 16]]) == raw
    assert clean_selection(raw, rects=[[0, 2, 120, 16]]) == raw
    assert clean_selection(raw, rects=[None, 42]) == raw


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 应用")
def test_capture_passes_cleaned_and_raw_text(monkeypatch):
    from glance import app
    raw = "Here is a very long line with an\nunexpected hard break."
    capture = NS(selection_info=lambda: {"text": raw})
    calls = []
    fake = NS(capture=capture, cfg={}, engine=None, show_translate=lambda *args: calls.append(args))
    monkeypatch.setattr(app.win32, "foreground_is_pdf", lambda: True)
    monkeypatch.setattr(app, "copy_selection_text", lambda: raw)
    app.App.translate_selection(fake)
    fake.cfg["clean_selection"] = False
    app.App.translate_selection(fake, skip_uia=True)
    cleaned = raw.replace("\n", " ")
    assert calls == [(cleaned, raw, cleaned), (raw, raw, cleaned)]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 应用")
def test_streaming_does_not_overwrite_later_request(monkeypatch):
    from glance import app, translate
    calls = []
    fake = app.App.__new__(app.App)
    fake.__dict__.update(
        _translate_lock=threading.Lock(), _translate_seq=0, engine=None, hover=NS(visible=False),
        cfg={"online_translate": True}, prefs=lambda: {}, wm=NS(
            call=lambda n, f, d: calls.append((f, d)), show_window=lambda n: None))
    entered, release = threading.Event(), threading.Event()

    def network(text, *, on_delta, cancelled, force):
        assert not cancelled()
        on_delta("最" if force else "旧")
        if text == "first":
            entered.set()
            assert release.wait(5)
            assert cancelled()
            on_delta("旧内容")
            return "旧内容"
        assert force
        return "最新结果"

    monkeypatch.setattr(translate, "translate", network)
    t = threading.Thread(target=fake.show_translate, args=("first",))
    t.start()
    assert entered.wait(5)
    fake.show_translate("second", force=True)
    release.set()
    t.join(5)
    assert not t.is_alive()
    assert [(name, d["requestId"]) for name, d in calls] == [
        ("render", 1), ("progress", 1), ("render", 2), ("progress", 2), ("render", 2)]
    assert calls[3][1]["text"] == "最"
    assert calls[-1][1]["translated"] == "最新结果"
    fake.cancel_translation()
    assert fake._translate_seq == 3
