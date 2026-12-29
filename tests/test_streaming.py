"""仅用回环地址验证逐段收取、兼容接口、取消、协议及出错行为。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import pytest

from glance import openai_translation as client
from glance.config import Config


@pytest.mark.parametrize("base", [
    "https://a.invalid/api", "https://a.invalid:444/v1", "https://a.invalid",
    "http://localhost:5412/v1", "http://127.0.0.1:8080", "http://[::1]:7555/v1",
])
def test_compatible_base(base):
    for suffix, protocol in [("", "auto"), ("/chat/completions", "chat"), ("/responses", "responses")]:
        o = client.Options.parse({"base_url": base + suffix + "/"})
        assert o.protocol == protocol and o.base_url == base
        assert o.chat == (protocol != "responses")
        assert o == client.Options.parse(o)


@pytest.mark.parametrize("base", [
    "", "http://host.invalid/v1", "https://example.com/../secret", "https://example.com/a?token=secret",
    "https://api.openai.com@other.invalid/v1", "file:///tmp/x", "https://a.invalid/v1#test",
    "https://example.com:abc/v1", "https://a.invalid/ sk-123456789", "https://a.invalid/%2e%2e",
    "https://a.invalid/sk-123456789", "http://localhost.invalid/v1", "https://a.invalid\\@x", None,
])
def test_bad_address_rejected(base):
    with pytest.raises(client.TranslationError):
        client.Options.parse({"base_url": base})


def test_damaged_manual_config_cannot_redirect_text(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"online_translate": True, "openai_enabled": True,
                                "openai_options": {"base_url": "http://nonlocal.invalid"},
                                "openai_profiles": [None, {}, {"base_url": "bad"}]}))
    cfg = Config(path)
    assert not cfg["online_translate"] and not cfg["openai_enabled"] and not cfg["openai_profiles"]


def test_config_does_not_expose_unknown_profile_fields(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"openai_profiles": [{"base_url": "https://test.invalid/v1",
                                                    "model": "a/b:c", "key": "unexpected"}]}))
    cfg = Config(path)
    assert "unexpected" not in repr(cfg["openai_profiles"])
    assert cfg["openai_profiles"][0]["model"] == "a/b:c"


@pytest.mark.parametrize("chat", [False, True])
def test_local_request_and_live_utf8_stream(monkeypatch, chat):
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    first = threading.Event()
    capture = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            capture.update(path=self.path, auth=self.headers["Authorization"],
                           body=json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=UTF-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def chunk(b):
                self.wfile.write(b"%x\r\n" % len(b) + b + b"\r\n")
                self.wfile.flush()

            def send(text):
                event = ({"choices": [{"delta": {"content": text}}]} if chat else
                         {"type": "response.output_text.delta", "delta": text})
                wire = ("data: " + json.dumps(event, ensure_ascii=False) + "\r\n\r\n").encode()
                # 故意从一个汉字的中间断开网络块。
                cut = wire.index(text.encode()) + 1
                chunk(wire[:cut])
                chunk(wire[cut:])

            chunk(b": ping\r\n\r\n")
            send("早")
            capture["live"] = first.wait(2)
            send("上好。")
            if not chat:
                chunk(b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n')
            chunk(b"data: [DONE]\n\n")
            chunk(b"")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        deltas = []
        base = f"http://127.0.0.1:{server.server_port}/api/v1"
        opt = {"base_url": base, "protocol": "auto" if chat else "responses", "style": "precise",
               "prompt": "保留缩写。"}
        try:
            result = client.translate("Good morning.", "zh", api_key="fictional", model="gpt-6-luna",
                                      options=opt, on_delta=lambda d: (deltas.append(d), first.set()))
        finally:
            server.shutdown()
    assert capture["live"] and result == "早上好。" and deltas == ["早", "上好。"]
    assert capture["auth"] == "Bearer fictional"
    assert capture["path"] == "/api/v1/" + ("chat/completions" if chat else "responses")
    body = capture["body"]
    assert body["stream"] is True and "保留缩写" in str(body)
    if chat:
        assert body["reasoning_effort"] == "none" and "input" not in body
    else:
        assert body["reasoning"] == {"effort": "none"} and body["store"] is False


def test_protocol_without_reasoning_or_stream_and_json_fallback(monkeypatch):
    response = Mock(status_code=200, headers={"Content-Type": "application/json"})
    response.json.return_value = {"choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}]}
    post = Mock(return_value=response)
    monkeypatch.setattr(client.requests.Session, "post", post)
    for stream in (False, True):
        out = client.translate("Hi", "zh", api_key="dummy", model="vendor/model:fast",
                               options={"base_url": "https://example.invalid/v1", "stream": stream,
                                        "reasoning": "default"})
        assert out == "你好"
        assert "reasoning_effort" not in post.call_args.kwargs["json"]
        assert post.call_args.kwargs["stream"] == stream
        assert post.call_args.kwargs["allow_redirects"] is False


def test_cancelled_and_interrupted_stream(monkeypatch):
    response = Mock(status_code=200, headers={"Content-Type": "text/event-stream"})
    post = Mock(return_value=response)
    monkeypatch.setattr(client.requests.Session, "post", post)
    args = dict(text="A", target="zh", api_key="dummy", model="gpt-6-luna")
    with pytest.raises(client.Cancelled):
        client.translate(**args, cancelled=lambda: True)
    post.assert_not_called()
    response.iter_lines.return_value = [b'data: {"type":"response.output_text.delta","delta":"partial"}', b""]
    with pytest.raises(client.TranslationError, match="中断"):
        client.translate(**args)
    response.close.assert_called_once()
    response.iter_lines.return_value += [b'data: {"type":"response.failed"}', b""]
    parts = []
    with pytest.raises(client.Cancelled):
        client.translate(**args, on_delta=parts.append, cancelled=lambda: bool(parts))
    assert parts == ["partial"] and response.close.call_count == 2
