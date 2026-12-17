"""Account-scoped chat storage. Only identifiers and deletion state reach SQL in clear."""

import json
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException
from pydantic import BaseModel, Field

from medical_rag.config import Settings

ChatId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]


class Entry(BaseModel):
    id: ChatId
    createdAt: int = Field(ge=0, le=2**53 - 1)
    question: str = Field(min_length=1, max_length=4000)
    payload: dict[str, Any] | None = None


class History:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._initialized = False
        self._lock = threading.Lock()
        self._cipher = None
        try:
            key = bytes.fromhex(settings.chat_encryption_key)
            if len(key) == 32:
                self._cipher = AESGCM(key)
        except ValueError:
            pass

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        if not self._cipher or not self.settings.chat_db_password:
            raise HTTPException(503, "Chat sync is not configured.")
        try:
            with psycopg.connect(
                host=self.settings.chat_db_host,
                port=self.settings.chat_db_port,
                user="chat",
                dbname="chat",
                password=self.settings.chat_db_password,
                connect_timeout=4,
                options="-c statement_timeout=5000",
            ) as db:
                with self._lock:
                    if not self._initialized:
                        db.execute("""CREATE TABLE IF NOT EXISTS chat_history (
                            owner_id text NOT NULL, chat_id text NOT NULL, content bytea,
                            PRIMARY KEY (owner_id, chat_id))""")
                        db.commit()
                        self._initialized = True
                yield db
        except (psycopg.Error, InvalidTag, ValueError):
            raise HTTPException(503, "Chat sync is temporarily unavailable.") from None

    def _encrypt(self, owner: str, chat: dict) -> bytes:
        nonce = os.urandom(12)
        data = json.dumps(chat, ensure_ascii=False).encode()
        return nonce + self._cipher.encrypt(nonce, data, f"{owner}:{chat['id']}".encode())

    def _decrypt(self, owner: str, chat_id: str, content: bytes) -> dict:
        return json.loads(
            self._cipher.decrypt(content[:12], content[12:], f"{owner}:{chat_id}".encode())
        )

    def list_chats(self, owner: str) -> list[dict]:
        with self.connection() as db:
            rows = db.execute(
                "SELECT chat_id, content FROM chat_history WHERE owner_id=%s AND content IS NOT NULL",
                (owner,),
            )
            return [self._decrypt(owner, chat_id, content) for chat_id, content in rows]

    def save(self, owner: str, chat_id: str, entry: Entry) -> None:
        if len(entry.model_dump_json().encode()) > 1024 * 1024:
            raise HTTPException(413, "Chat entry too large.")
        with self.connection() as db:
            # NULL is a deletion marker. Even a retried first write cannot revive a chat.
            chat = {"id": chat_id, "createdAt": entry.createdAt, "entries": []}
            db.execute(
                "INSERT INTO chat_history VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (owner, chat_id, self._encrypt(owner, chat)),
            )
            (content,) = db.execute(
                "SELECT content FROM chat_history WHERE owner_id=%s AND chat_id=%s FOR UPDATE",
                (owner, chat_id),
            ).fetchone()
            if content is None:
                raise HTTPException(410, "Chat deleted.")
            chat = self._decrypt(owner, chat_id, content)
            entries = {item["id"]: item for item in chat["entries"]}
            if entry.payload is None and entry.id in entries:
                return
            entries[entry.id] = entry.model_dump()
            chat["entries"] = sorted(entries.values(), key=lambda e: e["createdAt"])[-50:]
            chat["updatedAt"] = time.time_ns() // 1_000_000
            db.execute(
                "UPDATE chat_history SET content=%s WHERE owner_id=%s AND chat_id=%s",
                (self._encrypt(owner, chat), owner, chat_id),
            )

    def delete(self, owner: str, chat_id: str) -> None:
        with self.connection() as db:
            db.execute(
                """INSERT INTO chat_history VALUES (%s,%s,NULL)
                   ON CONFLICT (owner_id, chat_id) DO UPDATE SET content=NULL""",
                (owner, chat_id),
            )
