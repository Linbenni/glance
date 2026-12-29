# -*- coding: utf-8 -*-
"""按英文选区的段落、行框和词头还原排版断行。"""
from __future__ import annotations

import re

# 说话人、章节、列表项目必须从新行开始。缩进和列间距也有语义。
_START = re.compile(
    r"^(?:[-*•‣·–—▸▪►>]\s|[#•◆●]|(?:\d{1,3}|[A-Za-z]|[ivxIVX]{2,5})[.)、]\s"
    r"|\((?:\d{1,3}|[A-Za-z])\)\s|[A-Z][\w.'’\-]*(?:\s+[A-Z][\w.'’\-]*){0,3}\s*[:：]"
    r"|(?:Chapter|Section|Figure|Table|Lesson|Part) \d+\b)")
_FIXED = re.compile(r"(?:\t|\S {3,}\S|\||://|[{}]|^\s*(?:\x60{3}|~~~|//|#|def |class |import |from \S+ import ))")
_HYPHEN = re.compile(r"([A-Za-z]{2,})[-‐\u00ad]$")
_CONT = re.compile(r"""^(?:[a-z]|[‘("'“][a-z]|[,;.)?!])""")
_END = re.compile(r"""[.?!…:]["'’”)\]]*$""")
_WORD = re.compile(r"[A-Za-z]+")


def _layout(lines, rects):
    """只有文本行与可见行框能一一对应时才采信几何信息。"""
    if not rects or len(rects) != len(lines):
        return {}
    try:
        boxes = [(float(x), float(y), float(w), float(h)) for x, y, w, h in rects]
        if any(w <= 0 or h <= 0 for x, y, w, h in boxes):
            return {}
        edge = max(x + w for x, y, w, h in boxes)
        result = {}
        for i, (a, b) in enumerate(zip(boxes, boxes[1:])):
            x, y, w, h = a
            nx, ny, nw, nh = b
            if not (0.5 * h <= ny - y <= 1.8 * h and 0.7 * h <= nh <= 1.35 * h) or nx - x > 1.6 * h:
                result[i] = False  # 大行距、变字号、分栏、下一段缩进
            elif edge - (x + w) <= 1.4 * h:
                result[i] = True
        return result
    except (TypeError, ValueError):
        return {}


def _joiner(a, b, pdf, aligned, known):
    left, right = a.strip(), b.strip()
    if not left or not right or aligned is False or _START.match(right):
        return None
    # 对话行可能在说话人后带着用于对齐的大块空格。
    if _FIXED.search(_START.sub("", left).lstrip()) or _FIXED.search(right):
        return None
    if "\t" in b or (b.startswith("  ") and not aligned):
        return None
    if not _WORD.search(left) or not _WORD.search(right):
        return None
    if re.search(r"[\u3400-\u9fff]", left[-6:] + right[:6]):
        return None
    tail, head = _HYPHEN.search(left), re.match(r"[a-z]+", right)
    if tail and head:
        if left.endswith("\u00ad"):
            return ""
        first, second = tail[1].lower(), head[0]
        if known and known(first + second) and not known(first + "-" + second):
            return ""
        return left[-1]  # 真正的连字符或未知术语，保留字形，不再追加空格
    if left.isupper() or right.isupper() or _END.search(left):
        return None
    if len(left.split()) <= 7 and left.istitle() and not _START.match(left):
        return None
    if not _CONT.match(right):
        if not (re.match(r"[A-Z]", right) and
                (left.endswith((",", ";")) or (len(left) >= 36 and (pdf or aligned)))):
            return None
    if len(left) < 24 and not (aligned or pdf or left.endswith((",", ";"))):
        return None
    if len(left) < 12 and not aligned and not (pdf and re.search(r"\b(?:we|I|you|he|she|it|the|and|to|of)$", left)):
        return None
    return "" if right[0] in ",;.)?!" else " "


def clean_selection(text: str, *, pdf=False, rects=None, known=None) -> str:
    """推断英文段落内的排版断行。纯剪贴板选区没有行框时使用较保守的规则。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > 6000 or not _WORD.search(text):
        return text
    lines = text.replace("\u2028", "\n").replace("\u2029", "\n\n").split("\n")
    if len(lines) == 1:
        return text
    layout = _layout(lines, rects)
    result = [lines[0]]
    fenced = False
    for i, (a, b) in enumerate(zip(lines, lines[1:])):
        if a.lstrip().startswith(("~~~", "\x60" * 3)):
            fenced = not fenced
        sep = None if fenced else _joiner(a, b, pdf, layout.get(i), known)
        if sep is None:
            result.append(b)
        else:
            prev = result[-1].rstrip()
            if _HYPHEN.search(prev) and sep != " ":
                prev = prev[:-1]
            result[-1] = prev + sep + b.lstrip()
    return "\n".join(result)
