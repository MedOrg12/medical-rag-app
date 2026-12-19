import os
from dataclasses import replace
from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidTag

from medical_rag.history import History
from tests.test_auth import FakeAuthenticator, _bearer, _client, _settings


def test_history_requires_real_account_and_configuration(tmp_path):
    settings = _settings(tmp_path)
    client = _client(settings, FakeAuthenticator(settings))
    assert client.get("/chats").status_code == 401
    assert client.get("/chats", headers=_bearer("user-token")).status_code == 503
    assert _client(replace(settings, auth_disabled=True)).get("/chats").status_code == 401


def test_encryption_binds_account_and_chat(tmp_path):
    store = History(_settings(tmp_path, chat_encryption_key=os.urandom(32).hex()))
    chat = {"id": "abc", "entries": [{"question": "private question"}]}
    ciphertext = store._encrypt("alice", chat)
    assert b"private question" not in ciphertext
    assert ciphertext != store._encrypt("alice", chat)
    assert store._decrypt("alice", "abc", ciphertext) == chat
    for owner, chat_id in [("alice", "def"), ("bob", "abc")]:
        with pytest.raises(InvalidTag):
            store._decrypt(owner, chat_id, ciphertext)


@pytest.mark.skipif(not os.getenv("CHAT_TEST_POSTGRES"), reason="Requires the chat-db service")
def test_postgres_sync(tmp_path):
    from dotenv import dotenv_values

    env = {**dotenv_values(), **os.environ}
    settings = _settings(
        tmp_path,
        chat_db_port=int(env.get("CHAT_DB_PORT", "55432")),
        chat_db_password=env["CHAT_DB_PASSWORD"],
        chat_encryption_key=os.urandom(32).hex(),
    )
    auth = FakeAuthenticator(settings)
    owner = uuid4().hex
    auth.tokens = {"first": owner, "second": uuid4().hex}
    client = _client(settings, auth)
    client.headers.update(_bearer("first"))
    store = History(settings)
    entry = {"id": "one", "createdAt": 100, "question": "private question", "payload": None}
    try:
        assert client.put("/chats/abc", json=entry).status_code == 204
        assert (
            client.put("/chats/abc", json=dict(entry, id="two", createdAt=101)).status_code == 204
        )
        entry["payload"] = {"answer": "private answer"}
        assert client.put("/chats/abc", json=entry).status_code == 204
        response = client.get("/chats")
        assert "no-store" in response.headers["cache-control"]
        entries = response.json()[0]["entries"]
        assert entries[0] == entry and entries[1]["id"] == "two"
        assert client.get("/chats", headers=_bearer("second")).json() == []
        with store.connection() as db:
            (content,) = db.execute(
                "SELECT content FROM chat_history WHERE owner_id=%s", (owner,)
            ).fetchone()
            assert b"private question" not in content and b"private answer" not in content
        wrong_key = replace(settings, chat_encryption_key=os.urandom(32).hex())
        assert _client(wrong_key, auth).get("/chats", headers=_bearer("first")).status_code == 503
        assert client.delete("/chats/abc").status_code == 204
        assert client.put("/chats/abc", json=entry).status_code == 410
        assert client.get("/chats").json() == []
    finally:
        with store.connection() as db:
            db.execute("DELETE FROM chat_history WHERE owner_id=%s", (owner,))
