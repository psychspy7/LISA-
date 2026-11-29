"""Deliberate persistent SQLite + BM25 memory store with supersession & secret guard.

Contracts enforced:
- Parameterized SQLite persistence (<data_dir>/lisa.db) across restarts & SQLi-safe
- Deduplication on normalized active facts
- Automatic supersession when a newer correction updates an attribute (city/deadline/tea)
- Strict secret rejection via lisa_protocol.config.contains_secret_value()
- BM25 retrieval strictly scoped to Owner queries (Visitors never read owner memory)
"""
from __future__ import annotations

import logging
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any
import uuid

from lisa_protocol.config import contains_secret_value

logger = logging.getLogger(__name__)

_STOPWORDS = frozenset(
    "a an the is are was were be been being have has had do does did will would could should"
    " may might shall can i me my we our you your he she it its they them their this that"
    " these those and or but not of in on at to for with by from up out about as actually"
    " moved switched changed updated now instead user owner what where when which who whom"
    " does favorite like likes love loves prefer prefers live lives living".split()
)

_LOCATION_RE = re.compile(r"\b(?:live|lives|living|moved|relocated|city|town|from)\b", re.IGNORECASE)
_CORRECTION_CUE_RE = re.compile(r"\b(?:moved|switched|changed|actually|instead|updated|rescheduled)\b", re.IGNORECASE)


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[\w]+", (text or "").lower(), flags=re.UNICODE)
    return [t for t in tokens if t not in _STOPWORDS and len(t) > 1]


def _normalize_fact_key(fact: str) -> str:
    return re.sub(r"\s+", " ", (fact or "").strip().lower())


class BM25Index:
    """Lightweight pure-Python BM25 ranker."""

    K1 = 1.5
    B = 0.75

    def __init__(self, docs: list[str]) -> None:
        self._tokenized = [_tokenize(d) for d in docs]
        self._n = len(docs)
        self._avgdl = sum(len(t) for t in self._tokenized) / max(1, self._n)
        df: dict[str, int] = {}
        for toks in self._tokenized:
            for tok in set(toks):
                df[tok] = df.get(tok, 0) + 1
        self._idf = {
            term: math.log((self._n - freq + 0.5) / (freq + 0.5) + 1.0)
            for term, freq in df.items()
        }

    def search(self, query: str, top_k: int = 5) -> list[tuple[int, float]]:
        qtoks = _tokenize(query)
        if not qtoks or self._n == 0:
            return []
        scores: list[tuple[int, float]] = []
        for idx, doc_toks in enumerate(self._tokenized):
            dl = len(doc_toks)
            tf_map: dict[str, int] = {}
            for tok in doc_toks:
                tf_map[tok] = tf_map.get(tok, 0) + 1
            s = 0.0
            for qt in qtoks:
                tf = tf_map.get(qt, 0)
                if not tf:
                    continue
                idf = self._idf.get(qt, 0.0)
                denom = tf + self.K1 * (1.0 - self.B + self.B * dl / max(1.0, self._avgdl))
                s += idf * (tf * (self.K1 + 1.0)) / denom
            if s > 0.0:
                scores.append((idx, s))
        scores.sort(key=lambda x: x[1], reverse=True)
        return scores[:top_k]


class MemoryStore:
    """SQLite-backed Owner memory store."""

    MAX_FACT_LEN = 1000
    MAX_QUOTE_LEN = 1000

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    fact TEXT NOT NULL,
                    fact_norm TEXT NOT NULL,
                    category TEXT NOT NULL,
                    quote TEXT,
                    created_at TEXT NOT NULL,
                    superseded_by TEXT
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_active ON memories (superseded_by, category)"
            )
            self._conn.commit()

    def _should_supersede(self, old_fact: str, old_cat: str, new_fact: str, new_cat: str) -> bool:
        if old_cat.strip().lower() != new_cat.strip().lower():
            return False
        # Location pair ("lives in Delhi" -> "moved to Bengaluru")
        if _LOCATION_RE.search(old_fact) and _LOCATION_RE.search(new_fact):
            return True
        old_toks = set(_tokenize(old_fact))
        new_toks = set(_tokenize(new_fact))
        if not old_toks or not new_toks:
            return False
        overlap = old_toks & new_toks
        if len(overlap) >= 2:
            return True
        if len(overlap) >= 1 and _CORRECTION_CUE_RE.search(new_fact):
            return True
        union = old_toks | new_toks
        return (len(overlap) / max(1, len(union))) >= 0.34

    def add(self, fact: str, category: str = "general", quote: str | None = None) -> dict[str, Any]:
        clean_fact = (fact or "").strip()[: self.MAX_FACT_LEN]
        clean_cat = (category or "general").strip()[:64] or "general"
        clean_quote = quote.strip()[: self.MAX_QUOTE_LEN] if isinstance(quote, str) and quote.strip() else None

        if not clean_fact:
            raise ValueError("Memory fact cannot be empty.")
        if contains_secret_value(clean_fact) or contains_secret_value(clean_quote):
            raise ValueError("Memory entries must not store API keys or secret tokens.")

        norm = _normalize_fact_key(clean_fact)
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        with self._lock:
            # 1. Deduplicate identical active fact
            existing = self._conn.execute(
                "SELECT * FROM memories WHERE superseded_by IS NULL AND fact_norm = ?",
                (norm,),
            ).fetchone()
            if existing is not None:
                return dict(existing)

            # 2. Insert new fact
            new_id = str(uuid.uuid4())
            self._conn.execute(
                """
                INSERT INTO memories (id, fact, fact_norm, category, quote, created_at, superseded_by)
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (new_id, clean_fact, norm, clean_cat, clean_quote, now_iso),
            )

            # 3. Mark superseded active facts in same category
            candidates = self._conn.execute(
                "SELECT id, fact, category FROM memories WHERE superseded_by IS NULL AND id != ? AND category = ?",
                (new_id, clean_cat),
            ).fetchall()
            for row in candidates:
                if self._should_supersede(row["fact"], row["category"], clean_fact, clean_cat):
                    self._conn.execute(
                        "UPDATE memories SET superseded_by = ? WHERE id = ?",
                        (new_id, row["id"]),
                    )

            self._conn.commit()
            created = self._conn.execute("SELECT * FROM memories WHERE id = ?", (new_id,)).fetchone()
            return dict(created)

    def get_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, fact, category, quote, created_at, superseded_by "
                "FROM memories WHERE superseded_by IS NULL ORDER BY rowid ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def delete(self, item_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id = ?", (item_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def wipe(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories")
            self._conn.commit()
            return int(cur.rowcount or 0)

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        active = self.get_all()
        if not active:
            return []
        docs = [f"{item['fact']} {item.get('quote') or ''} {item['category']}" for item in active]
        idx = BM25Index(docs)
        hits = idx.search(query, top_k=top_k)
        if hits:
            return [active[i] for i, _ in hits]
        # Soft category / recency match for short queries like "Where do I live?" or "What tea should I make?"
        qlow = (query or "").lower()
        cat_hits: list[dict[str, Any]] = []
        if any(w in qlow for w in ("live", "city", "where", "location", "home")):
            cat_hits = [m for m in reversed(active) if m["category"].lower() in ("location", "city", "address")]
        elif any(w in qlow for w in ("tea", "coffee", "drink", "eat", "hobby", "favorite")):
            cat_hits = [m for m in reversed(active) if m["category"].lower() in ("preference", "hobby", "profile")]
        elif any(w in qlow for w in ("pet", "cat", "dog", "animal")):
            cat_hits = [m for m in reversed(active) if m["category"].lower() == "pet"]
        elif any(w in qlow for w in ("deadline", "schedule", "meeting", "when")):
            cat_hits = [m for m in reversed(active) if m["category"].lower() in ("schedule", "deadline")]
        return cat_hits[:top_k]

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
