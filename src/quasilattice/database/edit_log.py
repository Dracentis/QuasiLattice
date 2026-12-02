from __future__ import annotations

import hashlib
import logging
import sqlite3
import uuid

import rfc8785

logger = logging.getLogger("quasilattice")


# region edit_log
def read_edit_log_rows_after_time(
    cursor: sqlite3.Cursor, after_timestamp: float, limit: int = 500
) -> list[sqlite3.Row]:
    # TODO: Add auth
    """Returns a list of edit_log rows after after_timestamp."""
    cursor.execute(
        """
            SELECT * FROM edit_log
            WHERE timestamp > ?
            ORDER BY timestamp ASC LIMIT ?
            """,
        (after_timestamp, limit),
    )
    return cursor.fetchall()


def read_edit_log_rows_before_time(
    cursor: sqlite3.Cursor, before_timestamp: float, limit: int = 500
) -> list[sqlite3.Row]:
    # TODO: Add auth
    """Returns a list of edit_log rows before before_timestamp."""
    cursor.execute(
        """
            SELECT * FROM edit_log
            WHERE timestamp < ?
            ORDER BY timestamp DESC LIMIT ?
            """,
        (before_timestamp, limit),
    )
    return cursor.fetchall()


def read_edit_log_rows_after_hash(
    cursor: sqlite3.Cursor, after_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    # TODO: Add auth
    """Returns a list of edit_log rows after after_hash."""
    cursor.execute(
        """
            SELECT * FROM edit_log
            WHERE hash > ?
            ORDER BY hash ASC LIMIT ?
            """,
        (after_hash, limit),
    )
    return cursor.fetchall()


def read_edit_log_rows_before_hash(
    cursor: sqlite3.Cursor, before_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    # TODO: Add auth
    """Returns a list of edit_log rows before before_hash."""
    cursor.execute(
        """
            SELECT * FROM edit_log
            WHERE hash < ?
            ORDER BY hash DESC LIMIT ?
            """,
        (before_hash, limit),
    )
    return cursor.fetchall()


def write_edit_log(cursor: sqlite3.Cursor, edit_log: dict | sqlite3.Row | tuple):
    if isinstance(edit_log, dict):
        edit_log = convert_edit_log_to_tuple(edit_log)
    cursor.execute(
        "INSERT OR REPLACE INTO edit_log VALUES(?, ?, ?, ?, ?, ?, ?, ?) ",
        edit_log,
    )


def update_edit_log_read_accesses(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes | None,
    entry_hash: bytes,
    read_access_str: str,
):
    # TODO: Add auth
    if entry_uuid is not None:
        cursor.execute(
            "UPDATE edit_log SET read_access = ? WHERE entry_uuid = ?",
            (read_access_str, entry_uuid),
        )
    else:
        cursor.execute(
            "UPDATE edit_log SET read_access = ? WHERE entry_hash = ?",
            (read_access_str, entry_hash),
        )


def normalize_edit_log(edit_log: dict | sqlite3.Row | tuple) -> dict:
    # TODO: Add auth
    if isinstance(edit_log, tuple):
        return convert_edit_log_to_dict(edit_log)

    if isinstance(edit_log["entry_hash"], str):
        entry_hash_str = bytes.fromhex(edit_log["entry_hash"]).hex()
    else:
        entry_hash_str = bytes(edit_log["entry_hash"]).hex()

    if edit_log["entry_uuid"] is None:
        entry_uuid_str = None
    elif isinstance(edit_log["entry_uuid"], uuid.UUID):
        entry_uuid_str = str(edit_log["entry_uuid"])
    elif isinstance(edit_log["entry_uuid"], bytes):
        entry_uuid_str = str(uuid.UUID(bytes=edit_log["entry_uuid"]))
    else:
        entry_uuid_str = str(uuid.UUID(edit_log["entry_uuid"]))

    return {
        "entry_hash": entry_hash_str,
        "entry_uuid": entry_uuid_str,
        "is_deletion": bool(edit_log["is_deletion"]),
        "timestamp": float(edit_log["timestamp"]),
        "edited_by": str(edit_log["edited_by"]),
        "api_key_id": str(edit_log["api_key_id"])
        if edit_log["api_key_id"] is not None
        else None,
    }


def calculate_edit_log_hash(edit_log: dict | sqlite3.Row) -> bytes:
    hashable_dict = normalize_edit_log(edit_log)
    hashable_bytes = rfc8785.dumps(hashable_dict)
    return hashlib.sha256(hashable_bytes).digest()


def convert_edit_log_to_tuple(edit_log: dict | sqlite3.Row) -> tuple:
    read_access_str = edit_log["read_access"]
    edit_log = normalize_edit_log(edit_log)
    return (
        bytes.fromhex(edit_log["entry_hash"]),
        uuid.UUID(edit_log["entry_uuid"]).bytes
        if edit_log["entry_uuid"] is not None
        else None,
        edit_log["is_deletion"],
        edit_log["timestamp"],
        edit_log["edited_by"],
        edit_log["api_key_id"],
        calculate_edit_log_hash(edit_log),
        read_access_str,
    )


def convert_edit_log_to_dict(edit_log_tuple: sqlite3.Row | tuple) -> dict:
    edit_log_dict = {
        "entry_hash": edit_log_tuple[0],
        "entry_uuid": edit_log_tuple[1],
        "is_deletion": edit_log_tuple[2],
        "timestamp": edit_log_tuple[3],
        "edited_by": edit_log_tuple[4],
        "api_key_id": edit_log_tuple[5],
    }
    return normalize_edit_log(edit_log_dict)


# endregion