# -*- coding: utf-8 -*-
"""多词典合并查询。

    engine = DictEngine([(r'D:\\词典\\oaldpe.mdx', '牛津高阶'), (r'...\\ecdict.csv', 'ECDICT')])
    engine.lookup('tests')    # -> [Entry, ...]（按词典顺序）
    engine.suggest('dict')    # -> ['dictionary', 'diction', ...]
"""
from __future__ import annotations

import secrets
from pathlib import Path

from .books import Entry, EcdictBook, open_book
from .blocks import ByteCache, MIB
from .native import available
from .morph import edit_distance, inflection_candidates


class DictEngine:
    def __init__(self, books: list[tuple[str, str | None]], cache_dir=None):
        """books: [(路径, 显示名), ...]；.mdx 按 MDict 读，.csv / .db 按 ECDICT 读。"""
        self.books: list = []
        self.generation = secrets.token_hex(8)
        self.previews = ByteCache(32 * MIB, 256)
        self.rendered = ByteCache(64 * MIB, 512)
        self.warming = False
        self.errors: list[tuple[str, str]] = []  # [(显示名, 原因)]
        for path, name in books:
            label = name or Path(path).stem
            if not Path(path).exists():
                self.errors.append((label, "找不到文件"))
                continue
            try:
                self.books.append(open_book(path, name, cache_dir))
            except Exception as e:
                self.errors.append((label, repr(e)))

    def preload(self, budget_mb: int, cancelled=lambda: False, report=lambda msg: None):
        """先发布词头索引。随后在后台逐本校验并装入正文，超出预算仍可按块查询。"""
        budget = budget_mb * MIB
        self.warming = True
        try:
            for b in self.mdx_books:
                if cancelled():
                    return
                blocks = b.blocks
                if blocks is None or blocks.total > budget:
                    continue
                try:
                    if blocks.preload(cancelled):
                        budget -= blocks.total
                except Exception as exc:
                    report(f"{b.name} 全文预载失败，改用按需读取（{type(exc).__name__}）")
            for b in self.books:
                if cancelled():
                    return
                if isinstance(b, EcdictBook):
                    try:
                        b.preload(budget)
                        budget -= b.memory_bytes
                    except Exception as exc:
                        report(f"{b.name} 继续使用磁盘索引（{type(exc).__name__}）")
            # 两个缓存只按实际访问量增长，给词典正文留足空间。
            self.previews.budget = min(budget // 4, 512 * MIB)
            self.rendered.budget = min(budget // 2, 1024 * MIB)
        finally:
            self.warming = False

    def memory_status(self):
        loaded = [b.blocks.total for b in self.mdx_books if b.blocks and b.blocks.loaded is not None]
        sqlite = [b.memory_bytes for b in self.books if isinstance(b, EcdictBook) and b.memory_bytes]
        return {"loaded": len(loaded) + len(sqlite), "total": len(self.books),
                "mb": round((sum(loaded) + sum(sqlite)) / MIB), "warming": self.warming,
                "rust": available()}

    @property
    def ecdict(self) -> EcdictBook | None:
        for b in self.books:
            if isinstance(b, EcdictBook):
                return b
        return None

    @property
    def mdx_books(self) -> list:
        return [b for b in self.books if b.kind == "mdx"]

    def contains(self, word: str) -> bool:
        """只查精确词头，避免为了还原 PDF 断词解压整条正文。"""
        for book in self.mdx_books:
            if book.contains(word):
                return True
        ecdict = self.ecdict
        return ecdict is not None and ecdict.row(word) is not None

    def lookup(self, word: str) -> list[Entry]:
        out: list[Entry] = []
        for book in self.books:
            out.extend(book.lookup(word))
        return out

    def lookup_mdx(self, word: str) -> list[Entry]:
        out: list[Entry] = []
        for book in self.mdx_books:
            out.extend(book.lookup(word))
        return out

    def suggest(self, prefix: str, limit: int = 8) -> list[str]:
        seen: list[str] = []
        for book in self.books:
            for w in book.suggest(prefix, limit):
                if w not in seen:
                    seen.append(w)
                if len(seen) >= limit:
                    return seen
        return seen

    def fuzzy(self, word: str, limit: int = 5, max_dist: int = 2) -> list[str]:
        """拼写纠错候选（跨词典汇总，距离近的在前；距离一样时常用词在前）。"""
        scored: dict[str, int] = {}
        for book in self.books:
            for w in book.fuzzy(word, max_dist):
                scored.setdefault(w, edit_distance(w, word.casefold(), max_dist))
        rank = {w: self.rank(w) or 10 ** 9 for w in scored}
        return sorted(scored, key=lambda w: (scored[w], rank[w], len(w), w))[:limit]

    def _rank(self, word: str) -> int | None:
        ranks = [r for r in (b.rank(word) for b in self.books) if r]
        return min(ranks) if ranks else None

    def rank(self, word: str) -> int | None:
        """词频排名（越小越常用）。ECDICT 只给原形标了词频：变形词（plays、researchers）用原形的。"""
        for w in inflection_candidates(word) or [word]:  # 第一个就是词本身
            r = self._rank(w)
            if r:
                return r
        return None

    def book(self, path: str):
        for b in self.books:
            if b.path == path:
                return b
        return None

    def book_by_id(self, bid: str):
        for b in self.books:
            if b.id == bid:
                return b
        return None
