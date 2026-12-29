# -*- coding: utf-8 -*-
"""词典原版排版：读取 .mdd 资源（发音、图片、样式），把词条 HTML 改写成能在界面里安全显示的样子。

- 同目录的 xxx.mdd / xxx.1.mdd … 以及散放在词典目录里的 css、图片都算资源
- 资源不再内嵌成 base64：页面通过本机资源服务按地址取（见 server.py），首次渲染不卡
- sound://… 改成 data-sound，点了播放；entry://… 改成 data-entry，点了跳到那个词
- 去掉脚本、事件属性、iframe 等，词典 HTML 只当内容显示
"""
from __future__ import annotations

import mimetypes
import os
import re
import threading
import urllib.parse
from html import escape
from html.parser import HTMLParser
from pathlib import Path

from .blocks import RecordBlocks, indexed_reader

MIME = {
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".oga": "audio/ogg",
    ".opus": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".spx": "audio/ogg",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".svg": "image/svg+xml", ".webp": "image/webp", ".bmp": "image/bmp", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf",
    ".css": "text/css; charset=utf-8", ".js": "text/javascript",
}


def norm_key(ref: str) -> str:
    """资源路径统一成 mdd 里的写法：反斜杠开头、小写。"""
    ref = ref.replace("/", "\\").lstrip(".")
    if not ref.startswith("\\"):
        ref = "\\" + ref
    return ref.lower()


def clean_ref(ref: str) -> str:
    """去掉 sound:// file:// 之类的前缀和 ?#，解码 %xx。"""
    ref = (ref or "").strip()
    ref = re.sub(r"^(sound|file|mdd|mdict)://", "", ref, flags=re.I)
    ref = re.split(r"[?#]", ref, maxsplit=1)[0]
    return urllib.parse.unquote(ref)


def mime_of(ref: str) -> str:
    ext = Path(ref).suffix.lower()
    return MIME.get(ext) or mimetypes.guess_type(ref)[0] or "application/octet-stream"


def ref_path(ref: str) -> str:
    """资源引用 → 地址里的路径部分（正斜杠、逐段转义）。"""
    ref = clean_ref(ref).replace("\\", "/").lstrip("/")
    return "/".join(urllib.parse.quote(p) for p in ref.split("/") if p not in ("", ".", ".."))


def loose_file(directory: Path, ref: str) -> bytes | None:
    """只在词典目录中读取散文件。样式和字体无须等 MDD 的录音索引完成。"""
    ref = clean_ref(ref)
    if not ref or re.match(r"^(https?:|data:)", ref, re.I):
        return None
    try:
        p = (directory / ref.replace("\\", "/").lstrip("/")).resolve()
        if directory in p.parents and p.is_file():
            return p.read_bytes()
    except (ValueError, OSError, RuntimeError):
        return None
    return None


class Resources:
    """一本 mdx 词典的附属资源。"""

    def __init__(self, mdx_path: str):
        self.dir = Path(mdx_path).resolve().parent
        self.stem = Path(mdx_path).stem
        self._mdds: list[tuple[object, list, dict[str, int]]] = []
        self._blocks = {}
        self._lock = threading.Lock()
        self.errors: list[str] = []
        for p in self._mdd_paths():
            try:
                from mdict_utils.base.readmdict import MDD
                # mdict-utils 通过区分大小写的 .mdd 后缀决定是否返回二进制。
                md = indexed_reader(MDD)(str(p.with_suffix(".mdd") if os.name == "nt" else p))
                keys = md._key_list
                index = {norm_key(k.decode("utf-8", "ignore")): i for i, (_o, k) in enumerate(keys)}
                self._mdds.append((md, keys, index))
                self._blocks[id(md)] = RecordBlocks.optional(md, resource=True)
            except Exception as e:
                self.errors.append(f"{p.name}: {e!r}")

    def _mdd_paths(self) -> list[Path]:
        # 有的词典把主文件当作第一卷，下一卷直接从 .2.mdd 开始。
        pattern = re.compile(re.escape(self.stem) + r"(?:\.(\d+))?\.mdd", re.I)
        volumes = []
        for p in self.dir.iterdir():
            m = pattern.fullmatch(p.name)
            if m and p.is_file():
                volumes.append((int(m[1]) if m[1] else -1, p))
        return [p for _, p in sorted(volumes)]

    @property
    def has_mdd(self) -> bool:
        return bool(self._mdds)

    def get(self, ref: str) -> bytes | None:
        """取资源内容：先找词典目录里的散文件，再找 mdd。"""
        # 1. 散放的文件（只允许在词典目录里，防止 ../ 跳出去）
        data = loose_file(self.dir, ref)
        if data is not None:
            return data
        # 2. mdd
        ref = clean_ref(ref)
        if not ref or re.match(r"^(https?:|data:)", ref, re.I):
            return None
        key = norm_key(ref)
        with self._lock:
            for md, keys, index in self._mdds:
                i = index.get(key)
                if i is None:
                    continue
                try:
                    from mdict_utils import reader
                    blocks = self._blocks.get(id(md))
                    if blocks is not None:
                        try:
                            return blocks.record(i)
                        except (ValueError, OSError, AttributeError, IndexError, AssertionError):
                            pass  # 未识别的压缩方式交给原读取器
                    offset, raw_key = keys[i]
                    length = keys[i + 1][0] - offset if i + 1 < len(keys) else -1
                    return reader.get_record(md, raw_key, offset, length)
                except Exception as e:
                    self.errors.append(f"{ref}: {e!r}")
        return None


# 只在选择器位置把 html/body 换成词条根节点（一次性全局替换，几十 KB 的样式表也是毫秒级）
_ROOT_RE = re.compile(r"(?<![\w.#-])(html|body)(?![\w-])(?=[^{}]*\{)", re.I)
_URL_RE = re.compile(r"""url\(\s*(['"]?)([^'")]+)\1\s*\)""", re.I)


def rewrite_css(text: str, url_for=None) -> str:
    """样式表改写：html/body 选择器 → .ww-root；url_for 给出时把相对 url() 换成资源地址。

    url_for 返回 None 时，保留浏览器可以自行解析的相对地址。
    """
    text = _ROOT_RE.sub(".ww-root", text)
    if url_for is not None:
        def url(m):
            ref = m.group(2).strip()
            if ref.lower().startswith(("data:", "http:", "https:", "#")):
                return m.group(0)
            target = url_for(ref)
            return f'url("{target}")' if target is not None else m.group(0)
        text = _URL_RE.sub(url, text)
    return text


# ---------------- HTML 改写 ----------------
DROP_WITH_CONTENT = {"script", "iframe", "object", "noscript", "title", "template"}
DROP_TAG = {"base", "meta", "link", "html", "body", "form", "input", "button", "frame", "frameset", "embed"}
VOID = {"area", "br", "col", "hr", "img", "source", "track", "wbr"}
# 词典自定义的释义、例句、习语、短语动词中的单词链接。help:、xid: 等仅用于原客户端。
_ENTRY_PREFIX = re.compile(r"^(?:entry://|bword://|(?:d|x|xi|xp):(?://)?)", re.I)


class _Rewriter(HTMLParser):
    def __init__(self, url_for):
        super().__init__(convert_charrefs=False)
        self.url_for = url_for
        self.out: list[str] = []
        self.css_refs: list[str] = []
        self.skip = 0
        self.in_head = False
        self.in_style = False

    def _attrs(self, tag: str, attrs) -> str:
        keep = []
        for name, value in attrs:
            name = name.lower()
            value = value or ""
            if name.startswith("on") or name in ("srcdoc", "formaction"):
                continue
            low = value.strip().lower()
            if low.startswith(("javascript:", "vbscript:")):
                continue
            if tag in ("a", "xhtml:a") and name == "href":
                if low.startswith("sound://"):
                    keep += [("data-sound", clean_ref(value)), ("href", "#")]
                elif _ENTRY_PREFIX.match(low):
                    target = urllib.parse.unquote(_ENTRY_PREFIX.sub("", value.strip()))
                    if target.startswith("#"):  # 同一词条内的锚点
                        keep.append(("href", target))
                    else:
                        keep += [("data-entry", target.split("#")[0]), ("href", "#")]
                elif low.startswith(("http://", "https://")):
                    keep += [("data-href", value), ("href", "#")]
                elif value.startswith("#"):
                    keep.append(("href", value))
                continue
            if name in ("src", "data-src") and tag in ("img", "image", "source", "audio"):
                if tag in ("source", "audio") and not low.startswith(("http", "data:")):
                    keep.append(("data-sound", clean_ref(value)))
                    continue
                if low.startswith(("http:", "https:", "data:")):
                    keep.append(("src", value))
                else:
                    keep += [("src", self.url_for(value)), ("loading", "lazy")]
                continue
            if name == "style" and "url(" in low:
                value = rewrite_css(value, self.url_for)
            keep.append((name, value))
        return "".join(f' {n}="{escape(v, quote=True)}"' for n, v in keep)

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in DROP_WITH_CONTENT:
            self.skip += 1
            return
        if self.skip:
            return
        if t == "head":
            self.in_head = True
            return
        if t == "body":
            self.in_head = False
        if self.in_head and t not in ("link", "style"):
            return
        if t == "link":
            d = dict((k.lower(), v or "") for k, v in attrs)
            href = d.get("href", "").strip()
            if ("stylesheet" in d.get("rel", "").lower().split() and href
                    and not href.lower().startswith(("javascript:", "vbscript:", "data:", "http:", "https:", "//"))):
                self.css_refs.append(href)
            return
        if t in DROP_TAG:
            return
        if t in ("audio", "source"):  # <audio src> 换成一个播放按钮
            a = self._attrs(t, attrs)
            if "data-sound" in a:
                self.out.append(f'<a href="#" class="ww-audio"{a}></a>')
            return
        if t == "style":
            self.in_style = True
        self.out.append(f"<{t}{self._attrs(t, attrs)}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in DROP_WITH_CONTENT:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if t == "head":
            self.in_head = False
            return
        if self.in_head and t != "style":
            return
        if t == "style":
            self.in_style = False
        if t in DROP_TAG or t in VOID or t == "audio":
            return
        self.out.append(f"</{t}>")

    def handle_data(self, data):
        if self.skip or (self.in_head and not self.in_style):
            return
        data = data.replace("\x00", "")
        if self.in_style:
            self.out.append(rewrite_css(data, self.url_for))
        else:
            self.out.append(escape(data, quote=False))

    def handle_entityref(self, name):
        if not self.skip and not self.in_head:
            self.out.append(f"&{name};")

    def handle_charref(self, name):
        if not self.skip and not self.in_head:
            self.out.append(f"&#{name};")

    def handle_comment(self, data):
        pass


_OXFORD_HEAD = re.compile(
    r'^<head><link rel="stylesheet" type="text/css" href="oalecd9\.css" />'
    r'<script [^<>]*></script></head>')


def _oxford_html(html, url_for):
    """仅对九版的固定页头启用。未识别的标记交回同一通用清洗器。"""
    from .native import oxford_markup
    head = _OXFORD_HEAD.match(html)
    if not head:
        return None
    parts = oxford_markup(html[head.end():].rstrip("\0"))
    if not parts:
        return None
    for i in range(1, len(parts), 2):
        p = _Rewriter(url_for)
        p.feed(parts[i])
        p.close()
        if p.skip or p.in_head or p.in_style or p.css_refs:
            return None
        parts[i] = "".join(p.out)
    return "".join(parts), [url_for("oalecd9.css")]


def rewrite_html(html: str, url_for) -> tuple[str, list[str]]:
    """返回 (改写后的 HTML, 引用的样式表地址列表)。url_for(ref) -> 资源地址。"""
    if html and "oalecd9.css" in html[:256]:
        try:
            fast = _oxford_html(html, url_for)
            if fast is not None:
                return fast
        except (ValueError, UnicodeError, AssertionError, OverflowError):
            pass
    p = _Rewriter(url_for)
    try:
        p.feed(html or "")
        p.close()
    except Exception:
        return escape(re.sub(r"<[^>]+>", " ", html or "")), []
    return "".join(p.out), [url_for(r) for r in p.css_refs]
