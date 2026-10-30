from __future__ import annotations

import logging
import sqlite3
import typing
import uuid

import rfc8785

logger = logging.getLogger("quasilattice")


def write_metadata_tree_rows_by_key_value(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    timestamp: float | None,
    key: str,
    value: typing.Any,
    parent_uuid: bytes | None = None,
) -> None:
    """Recursively writes key/value pairs to metadata_tree."""
    node_uuid = uuid.uuid4().bytes
    if (
        not isinstance(value, (dict, list))
        or isinstance(value, list)
        and len(value) < 500  # only store small(ish) lists
        and all(
            not isinstance(element, (dict, list)) for element in value
        )  # only simple lists
    ):
        stored_value = rfc8785.dumps(value).decode("utf-8")
    else:
        stored_value = None

    cursor.execute(
        "INSERT INTO metadata_tree VALUES(?, ?, ?, ?, ?, ?)",
        (node_uuid, entry_hash, timestamp, key, stored_value, parent_uuid),
    )

    if isinstance(value, dict):
        for child_key, child_value in value.items():
            write_metadata_tree_rows_by_key_value(
                cursor, entry_hash, timestamp, child_key, child_value, node_uuid
            )