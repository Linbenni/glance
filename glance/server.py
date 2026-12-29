# -*- coding: utf-8 -*-
"""本机资源服务（只监听 127.0.0.1，地址里带随机口令）：

  /<口令>/ui/<文件>          界面页面、样式、脚本
  /<口令>/r/<词典id>/<路径>   词典 mdd 里的图片、样式表、字体、录音（按需读取，不再整段内嵌）
  /<口令>/e/<临时编号>        已查词条的排版数据（大词条不经过界面库的脚本桥）
  /<口令>/v?t=文字&a=us       在线发音（有道，本地缓存）；拿不到返回 404，页面改用系统语音

词典样式表的根目录是对应词典的资源目录。
"""
from __future__ import annotations

import json
import posixpath
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .dictionary.blocks import ByteCache
from .dictionary.resources import clean_ref, mime_of, ref_path, rewrite_css
from .speech import online_voice


class ResourceServer:
    def __init__(self, ui_dir: Path, voice_dir: Path, get_engine, log=print):
        self.ui_dir = Path(ui_dir).resolve()
        self.voice_dir = Path(voice_dir)
        self.get_engine = get_engine
        self.log = log
        self.token = secrets.token_urlsafe(12)
        self._entries = ByteCache(1024 * 1024, 2048)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                try:
                    server._handle(self)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as e:
                    server.log(f"[资源服务] 请求失败 {type(e).__name__}")
                    try:
                        self.send_error(500)
                    except Exception:
                        pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}/{self.token}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="resources").start()

    def page(self, name: str) -> str:
        return f"{self.base}/ui/{name}.html"

    def res_url(self, bid: str, path: str) -> str:
        return f"{self.base}/r/{bid}/{path}"

    def entry_url(self, load, word, generation, index):
        # 地址里不含查询词，只能取出本窗口刚查过的指定词条。令牌过期时仍有脚本桥兜底。
        token = secrets.token_urlsafe(16)
        self._entries.put(token, (load, word, generation, index), 256 + 4 * len(word))
        return f"{self.base}/e/{token}"

    # ---------- 处理请求 ----------
    @staticmethod
    def _send(h, body: bytes, ctype: str, cache: bool = True) -> None:
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        h.end_headers()
        h.wfile.write(body)

    def _handle(self, h) -> None:
        url = urllib.parse.urlsplit(h.path)
        parts = url.path.lstrip("/").split("/", 2)
        if len(parts) < 2 or parts[0] != self.token:
            h.send_error(404)
            return
        kind, rest = parts[1], (parts[2] if len(parts) > 2 else "")
        if kind == "ui":
            p = (self.ui_dir / urllib.parse.unquote(rest)).resolve()
            if self.ui_dir not in p.parents or not p.is_file():
                h.send_error(404)
                return
            self._send(h, p.read_bytes(), mime_of(p.name) if p.suffix != ".html"
                       else "text/html; charset=utf-8", cache=False)
        elif kind == "e":
            record = self._entries.get(rest)
            if record is not None:
                load, word, generation, index = record
                data = load(word, generation, index)
                if data:
                    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    self._send(h, body, "application/json; charset=utf-8", cache=False)
                    return
            h.send_error(404)
        elif kind == "r":
            bid, _, ref = rest.partition("/")
            engine = self.get_engine()
            book = engine.book_by_id(bid) if engine is not None else None
            if book is None or not hasattr(book, "resources"):
                h.send_error(404)
                return
            ref = urllib.parse.unquote(ref)
            data = book.resource(ref) if hasattr(book, "resource") else book.resources().get(ref)
            if data is None:
                h.send_error(404)
                return
            if ref.lower().endswith(".css"):
                def url_for(path):
                    # 简单相对路径由浏览器按样式表地址解析。根路径和上级路径不能越过本书的资源根目录。
                    local = clean_ref(path).replace("\\", "/")
                    if (not local.startswith("/") and ".." not in local.split("/")
                            and "\\" not in path and "://" not in path):
                        return None
                    target = posixpath.normpath(posixpath.join("/", posixpath.dirname(ref), local))
                    return self.res_url(bid, ref_path(target))

                data = rewrite_css(data.decode("utf-8", "ignore"), url_for).encode("utf-8")
            self._send(h, data, mime_of(ref))
        elif kind == "v":
            q = urllib.parse.parse_qs(url.query)
            text = (q.get("t") or [""])[0]
            accent = (q.get("a") or ["us"])[0]
            data = online_voice(text, accent, self.voice_dir, self.log)
            if data is None:
                h.send_error(404)
                return
            self._send(h, data, "audio/mpeg")
        else:
            h.send_error(404)

    def close(self) -> None:
        try:
            self._entries.clear()
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass
