"""Tenant-scoped document listing for the public API."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


@dataclass(frozen=True, slots=True)
class DocumentSummary:
    document_id: str
    filename: str | None
    content_hash: str | None
    chunk_count: int
    created_at: datetime


def encode_cursor(created_at: datetime, item_id: str) -> str:
    raw = json.dumps([created_at.isoformat(), item_id]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        created_at, item_id = json.loads(base64.urlsafe_b64decode(padded.encode()))
        return datetime.fromisoformat(created_at), str(item_id)
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid cursor.") from exc


class DocumentCatalog(Protocol):
    def list(self, tenant_id: str, *, limit: int, cursor: str | None) -> tuple[list[DocumentSummary], str | None]: ...


class PostgresDocumentCatalog:
    def __init__(self, database_url: str, *, table_name: str = "rag_chunks") -> None:
        self.database_url = database_url
        self.table_name = table_name

    def list(self, tenant_id, *, limit, cursor):
        after = decode_cursor(cursor) if cursor else None
        query = sql.SQL(
            """
            SELECT document_id,
                   MAX(metadata->>'original_filename') AS filename,
                   MAX(metadata->>'content_hash') AS content_hash,
                   COUNT(*) AS chunk_count,
                   MIN(created_at) AS created_at
            FROM {table}
            WHERE metadata->>'tenant_id' = %(tenant)s
            GROUP BY document_id
            HAVING %(after_ts)s::timestamptz IS NULL
                OR (MIN(created_at), document_id) < (%(after_ts)s::timestamptz, %(after_id)s::text)
            ORDER BY created_at DESC, document_id DESC
            LIMIT %(limit)s
            """
        ).format(table=sql.Identifier(self.table_name))
        params = {"tenant": tenant_id, "after_ts": after[0] if after else None,
                  "after_id": after[1] if after else None, "limit": limit + 1}
        with psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5) as conn:
            if conn.execute("SELECT to_regclass(%s) AS t", (self.table_name,)).fetchone()["t"] is None:
                return [], None
            rows = conn.execute(query, params).fetchall()
        items = [DocumentSummary(**r) for r in rows[:limit]]
        next_cursor = encode_cursor(items[-1].created_at, items[-1].document_id) if len(rows) > limit else None
        return items, next_cursor
