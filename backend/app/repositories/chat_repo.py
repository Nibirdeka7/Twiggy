"""Raw parameterized SQL repository for conversations and messages."""

from __future__ import annotations

import json
import uuid
from typing import Any

from psycopg_pool import AsyncConnectionPool

from app.core.exceptions import DomainError


class ChatRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def ensure_conversation(
        self,
        *,
        user_id: str,
        conversation_id: str | None = None,
        title: str = "New Order Chat",
    ) -> str:
        """Return a valid conversation UUID owned by user_id, creating it if needed."""
        conv_uuid: str
        if conversation_id:
            try:
                conv_uuid = str(uuid.UUID(str(conversation_id)))
            except ValueError:
                conv_uuid = str(uuid.uuid4())
        else:
            conv_uuid = str(uuid.uuid4())

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT id, user_id FROM conversations WHERE id = %s",
                    (conv_uuid,),
                )
                row = await cur.fetchone()
                if row:
                    if str(row["user_id"]) != user_id:
                        raise DomainError(
                            code="CONVERSATION_FORBIDDEN",
                            message="You do not have access to this conversation.",
                            status_code=403,
                        )
                    return str(row["id"])

                safe_title = (title.strip()[:80] or "New Order Chat")
                await cur.execute(
                    """
                    INSERT INTO conversations (id, user_id, title)
                    VALUES (%s, %s, %s)
                    RETURNING id
                    """,
                    (conv_uuid, user_id, safe_title),
                )
                inserted = await cur.fetchone()
                return str(inserted["id"])

    async def append_message(
        self,
        *,
        conversation_id: str,
        role: str,
        content: str,
        tool_traces: list[dict[str, Any]] | None = None,
        usage_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO messages (conversation_id, role, content, tool_traces, usage_meta)
                        VALUES (%s, %s, %s, %s::jsonb, %s::jsonb)
                        RETURNING id, conversation_id, role, content, tool_traces, usage_meta, created_at
                        """,
                        (
                            conversation_id,
                            role,
                            content,
                            json.dumps(tool_traces or []),
                            json.dumps(usage_meta or {}),
                        ),
                    )
                    msg = await cur.fetchone()
                    await cur.execute(
                        "UPDATE conversations SET updated_at = NOW() WHERE id = %s",
                        (conversation_id,),
                    )
                    return msg

    async def get_conversation_with_messages(
        self,
        *,
        conversation_id: str,
        user_id: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        try:
            conv_uuid = str(uuid.UUID(str(conversation_id)))
        except ValueError as exc:
            raise DomainError(
                code="CONVERSATION_NOT_FOUND",
                message=f"Conversation '{conversation_id}' not found.",
                status_code=404,
            ) from exc

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, user_id, title, created_at, updated_at
                    FROM conversations
                    WHERE id = %s AND user_id = %s
                    """,
                    (conv_uuid, user_id),
                )
                conv = await cur.fetchone()
                if not conv:
                    raise DomainError(
                        code="CONVERSATION_NOT_FOUND",
                        message=f"Conversation '{conversation_id}' not found.",
                        status_code=404,
                    )

                await cur.execute(
                    """
                    SELECT id, role, content, tool_traces, usage_meta, created_at
                    FROM messages
                    WHERE conversation_id = %s
                    ORDER BY created_at ASC, id ASC
                    """,
                    (conv_uuid,),
                )
                messages = await cur.fetchall()
                return conv, messages

    async def get_recent_messages_and_state(
        self,
        *,
        conversation_id: str,
        user_id: str,
        limit: int = 12,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Load bounded recent messages + compact agent_state JSONB from Neon PG."""
        try:
            conv_uuid = str(uuid.UUID(str(conversation_id)))
        except ValueError:
            return [], {}

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT agent_state
                    FROM conversations
                    WHERE id = %s AND user_id = %s
                    """,
                    (conv_uuid, user_id),
                )
                conv_row = await cur.fetchone()
                if not conv_row:
                    return [], {}

                await cur.execute(
                    """
                    SELECT role, content, tool_traces
                    FROM (
                        SELECT id, role, content, tool_traces, created_at
                        FROM messages
                        WHERE conversation_id = %s
                        ORDER BY created_at DESC, id DESC
                        LIMIT %s
                    ) recent
                    ORDER BY created_at ASC, id ASC
                    """,
                    (conv_uuid, max(1, min(limit, 30))),
                )
                rows = await cur.fetchall()
                raw_state = conv_row.get("agent_state")
                return rows, dict(raw_state) if isinstance(raw_state, dict) else {}

    async def save_agent_state(
        self,
        *,
        conversation_id: str,
        user_id: str,
        agent_state: dict[str, Any],
    ) -> None:
        """Persist compact per-conversation agent state JSONB in Neon PG."""
        try:
            conv_uuid = str(uuid.UUID(str(conversation_id)))
        except ValueError:
            return

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE conversations
                    SET agent_state = %s::jsonb, updated_at = NOW()
                    WHERE id = %s AND user_id = %s
                    """,
                    (json.dumps(agent_state, default=str), conv_uuid, user_id),
                )
