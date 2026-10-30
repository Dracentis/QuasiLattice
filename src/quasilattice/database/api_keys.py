from __future__ import annotations

import hashlib
import logging
import sqlite3
import time

import rfc8785

import quasilattice
import quasilattice.database.read_access

logger = logging.getLogger("quasilattice")


# region api_keys
def read_api_keys(cursor: sqlite3.Cursor) -> list[sqlite3.Row]:
    cursor.execute("SELECT * FROM api_keys WHERE 1=1")
    return cursor.fetchall()


def read_api_key_by_id(cursor: sqlite3.Cursor, id: str) -> sqlite3.Row | None:
    cursor.execute(
        "SELECT * FROM api_keys WHERE id = ? ORDER BY timestamp DESC LIMIT 1",
        (id,),
    )
    return cursor.fetchone()


def read_api_key_by_hashed_key(
    cursor: sqlite3.Cursor, hashed_key: str
) -> sqlite3.Row | None:
    cursor.execute(
        "SELECT * FROM api_keys WHERE hashed_key = ? ORDER BY timestamp DESC LIMIT 1",
        (hashed_key,),
    )
    return cursor.fetchone()


def read_api_keys_by_hashed_key(
    cursor: sqlite3.Cursor, hashed_keys: list[str], limit: int = 500
) -> sqlite3.Row | None:
    cursor.execute(
        f"""SELECT * FROM api_keys
            WHERE hashed_key IN ({",".join("?" for hashed_key in hashed_keys)}) 
              AND is_deleted = 0
              AND timestamp = (
                SELECT MAX(timestamp)
                FROM api_keys AS api_keys2
                WHERE api_keys2.id = api_keys.id
              )
            ORDER BY timestamp DESC LIMIT ?
        """,
        (*hashed_keys,limit),
    )
    return cursor.fetchall()


def read_api_keys_by_owner(
    cursor: sqlite3.Cursor, owner: str, limit: int = 500
) -> list[sqlite3.Row]:
    cursor.execute(
        "SELECT * FROM api_keys WHERE owner = ? ORDER BY timestamp DESC LIMIT ?",
        (
            owner,
            limit,
        ),
    )
    return cursor.fetchall()


def write_api_key(cursor: sqlite3.Cursor, api_key_data: dict | sqlite3.Row | tuple):
    if isinstance(api_key_data, dict):
        api_key_data = convert_api_key_to_tuple(api_key_data)
    cursor.execute(
        "INSERT OR REPLACE INTO api_keys VALUES(?, ?, ?, ?, ?, ?, ?, ?) ",
        api_key_data,
    )
    if (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        # delete outdated rows
        cursor.execute(
            """
            DELETE FROM api_keys AS api_keys1
            WHERE api_keys1.timestamp < (
                SELECT MAX(timestamp) FROM api_keys WHERE id = api_keys1.id
            )
            """
        )


def delete_api_key(
    cursor: sqlite3.Cursor, api_key_id: str, edited_by: str, delete_access: bool = False
):
    api_key_data = read_api_key_by_id(cursor, api_key_id)
    if api_key_data is None or api_key_data["is_deleted"]:
        return  # api_key already deleted
    if delete_access:
        cursor.execute(
            "SELECT * FROM read_access WHERE read_access = ?",
            (api_key_id,),
        )
        # remove all read access granted to this api_key
        for read_access_row in cursor.fetchall():
            if read_access_row["entry_uuid"] is not None:
                quasilattice.database.read_access.remove_read_access_by_uuid(
                    cursor, read_access_row["entry_uuid"], api_key_id, edited_by
                )
            elif read_access_row["entry_hash"] is not None:
                quasilattice.database.read_access.remove_read_access_by_hash(
                    cursor, read_access_row["entry_hash"], api_key_id, edited_by
                )
        cursor.execute(
            "SELECT * FROM write_access WHERE write_access = ?",
            (api_key_id,),
        )
        # remove all write access granted to this api_key
        for write_access_row in cursor.fetchall():
            if write_access_row["entry_uuid"] is not None:
                quasilattice.database.read_access.remove_write_access_by_uuid(
                    cursor, write_access_row["entry_uuid"], api_key_id, edited_by
                )
            elif write_access_row["entry_hash"] is not None:
                quasilattice.database.read_access.remove_write_access_by_hash(
                    cursor, write_access_row["entry_hash"], api_key_id, edited_by
                )
    write_api_key(
        cursor,
        {
            "id": api_key_data["id"],
            "hashed_key": api_key_data["hashed_key"],
            "timestamp": time.time(),
            "owner": api_key_data["owner"],
            "is_deleted": True,
            "can_create_entries": api_key_data["can_create_entries"],
            "note": api_key_data["note"],
        },
    )


def normalize_api_key(api_key_data: dict | sqlite3.Row | tuple) -> dict:
    if isinstance(api_key_data, tuple):
        return convert_api_key_to_dict(api_key_data)
    return {
        "id": str(api_key_data["id"]),
        "hashed_key": str(api_key_data["hashed_key"]),
        "timestamp": float(api_key_data["timestamp"]),
        "owner": str(api_key_data["owner"]),
        "is_deleted": bool(api_key_data["is_deleted"]),
        "can_create_entries": bool(api_key_data["can_create_entries"]),
        "note": str(api_key_data["note"]) if api_key_data["note"] is not None else None,
    }


def calculate_api_key_hash(api_key_data: dict | sqlite3.Row | tuple) -> bytes:
    hashable_dict = normalize_api_key(api_key_data)
    hashable_bytes = rfc8785.dumps(hashable_dict)
    return hashlib.sha256(hashable_bytes).digest()


def convert_api_key_to_tuple(api_key_data: dict | sqlite3.Row):
    api_key_dict = normalize_api_key(api_key_data)
    return (
        api_key_dict["id"],
        api_key_dict["hashed_key"],
        api_key_dict["timestamp"],
        api_key_dict["owner"],
        api_key_dict["is_deleted"],
        api_key_dict["can_create_entries"],
        api_key_dict["note"],
        calculate_api_key_hash(api_key_dict),
    )


def convert_api_key_to_dict(api_key_tuple: sqlite3.Row | tuple) -> dict:
    api_key_dict = {
        "id": api_key_tuple[0],
        "hashed_key": api_key_tuple[1],
        "timestamp": api_key_tuple[2],
        "owner": api_key_tuple[3],
        "is_deleted": api_key_tuple[4],
        "can_create_entries": api_key_tuple[5],
        "note": api_key_tuple[6],
    }
    return normalize_api_key(api_key_dict)


# endregion