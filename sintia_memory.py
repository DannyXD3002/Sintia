"""Local long-term conversational memory for Sintia.

Stores complete conversation turns in SQLite and retrieves relevant ones
without requiring an embedding model or an external service.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

_TOKEN_RE = re.compile(r"[\wáéíóúüñ]{3,}", re.IGNORECASE)
_STOPWORDS = {
    "que", "con", "por", "para", "una", "uno", "unos", "unas", "como",
    "pero", "porque", "cuando", "donde", "desde", "hasta", "sobre",
    "esto", "esta", "este", "estos", "estas", "aquel", "aquella",
    "tengo", "tiene", "quiero", "puede", "puedo", "sería", "seria",
    "hacer", "haces", "hizo", "dijo", "dice", "también", "tambien",
    "muy", "más", "mas", "menos", "hay", "qué", "cual", "cuál",
    "quien", "quién", "del", "las", "los", "una", "unos", "sus",
    "mis", "nos", "les", "ellos", "ellas", "usted", "ustedes",
    "sintia", "hola", "buenas", "gracias", "favor",
}


class LocalMemory:
    """Thread-safe SQLite store for searchable, persistent conversation turns."""

    def __init__(self, path: Path, enabled: bool = True):
        self.path = Path(path)
        self.enabled = enabled
        self._lock = threading.RLock()
        if self.enabled:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                os.chmod(self.path.parent, 0o700)
            with self._connect() as db:
                db.execute(
                    """CREATE TABLE IF NOT EXISTS memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        user_text TEXT NOT NULL,
                        assistant_text TEXT NOT NULL
                    )"""
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at)"
                )
            if os.name != "nt":
                os.chmod(self.path, 0o600)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _terms(text: str) -> set[str]:
        return {
            token.casefold()
            for token in _TOKEN_RE.findall(text or "")
            if token.casefold() not in _STOPWORDS
        }

    def add_turn(self, user_text: str, assistant_text: str) -> None:
        if not self.enabled or not user_text.strip() or not assistant_text.strip():
            return
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO memories(created_at, user_text, assistant_text) VALUES (?, ?, ?)",
                (datetime.now().astimezone().isoformat(timespec="seconds"),
                 user_text.strip(), assistant_text.strip()),
            )
            # Keep the local database bounded.
            db.execute(
                "DELETE FROM memories WHERE id NOT IN "
                "(SELECT id FROM memories ORDER BY id DESC LIMIT 1000)"
            )

    def search(self, query: str, limit: int = 5) -> str:
        if not self.enabled:
            return ""
        terms = self._terms(query)
        if not terms:
            return ""
        with self._lock, self._connect() as db:
            rows = db.execute(
                "SELECT created_at, user_text, assistant_text FROM memories "
                "ORDER BY id DESC LIMIT 1000"
            ).fetchall()

        ranked = []
        for created_at, user_text, assistant_text in rows:
            user_terms = self._terms(user_text)
            answer_terms = self._terms(assistant_text)
            overlap = terms & (user_terms | answer_terms)
            if not overlap:
                continue
            # Prefer memories whose original user message matches the question.
            score = len(terms & user_terms) * 3 + len(terms & answer_terms)
            ranked.append((score, created_at, user_text, assistant_text))

        ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
        if not ranked or ranked[0][0] < 2:
            return ""
        selected = ranked[:max(1, min(limit, 8))]
        lines = [
            "Recuerdos locales relacionados con la consulta (úsalos solo si son pertinentes):"
        ]
        for _, created_at, user_text, assistant_text in selected:
            lines.append(
                f"- [{created_at}] La persona dijo: {user_text[:700]} "
                f"| Sintia respondió: {assistant_text[:900]}"
            )
        return "\n".join(lines)

    def clear(self) -> None:
        if not self.enabled:
            return
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM memories")
