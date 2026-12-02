from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger("quasilattice")


# region read
def read_api_keys(cursor: sqlite3.Cursor, limit: int = 500) -> list[sqlite3.Row]:
    cursor.execute(
        "SELECT * FROM api_keys WHERE 1=1 ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return cursor.fetchall()


def read_api_key_by_id(cursor: sqlite3.Cursor, key_id: str) -> sqlite3.Row | None:
    cursor.execute(
        "SELECT * FROM api_keys WHERE id = ?",
        (key_id,),
    )
    return cursor.fetchone()


def read_api_key_by_key_hash(cursor: sqlite3.Cursor, key_hash: str) -> sqlite3.Row | None:
    cursor.execute(
        "SELECT * FROM api_keys WHERE key_hash = ?",
        (key_hash,),
    )
    return cursor.fetchone()


def read_api_keys_by_key_hash(
    cursor: sqlite3.Cursor, key_hashes: list[str], limit: int = 500
) -> sqlite3.Row | None:
    cursor.execute(
        f"""SELECT * FROM api_keys
            WHERE key_hash IN ({",".join("?" for key_hash in key_hashes)}) 
            LIMIT ?
        """,
        (*key_hashes, limit),
    )
    return cursor.fetchall()


def read_api_keys_by_id(
    cursor: sqlite3.Cursor, key_ids: list[str], limit: int = 500
) -> sqlite3.Row | None:
    cursor.execute(
        f"""SELECT * FROM api_keys
            WHERE id IN ({",".join("?" for id in key_ids)}) 
            LIMIT ?
        """,
        (*key_ids, limit),
    )
    return cursor.fetchall()


def read_api_keys_by_owner(
    cursor: sqlite3.Cursor, owner: str, limit: int = 500
) -> list[sqlite3.Row]:
    cursor.execute(
        "SELECT * FROM api_keys WHERE owner = ? ORDER BY id DESC LIMIT ?",
        (
            owner,
            limit,
        ),
    )
    return cursor.fetchall()


# endregion


# region write
def write_api_key(cursor: sqlite3.Cursor, api_key_data: dict | sqlite3.Row | tuple):
    if isinstance(api_key_data, dict):
        api_key_tuple = convert_api_key_to_tuple(api_key_data)
    cursor.execute(
        "INSERT OR REPLACE INTO api_keys VALUES(?, ?, ?, ?, ?, ?, ?, ?) ",
        api_key_tuple,
    )


def delete_api_key(cursor: sqlite3.Cursor, api_key_id: str):
    cursor.execute(
        "DELETE FROM api_keys WHERE id = ?",
        (api_key_id,),
    )


def normalize_api_key(api_key_data: dict | sqlite3.Row | tuple) -> dict:
    if isinstance(api_key_data, tuple):
        return convert_api_key_to_dict(api_key_data)
    return {
        "id": str(api_key_data["id"]),
        "key_hash": str(api_key_data["key_hash"]),
        "owner": str(api_key_data["owner"]),
        "can_create_entries": bool(api_key_data["can_create_entries"]),
        "note": str(api_key_data["note"]) if api_key_data["note"] is not None else None,
    }


def convert_api_key_to_tuple(api_key_data: dict | sqlite3.Row) -> tuple:
    api_key_dict = normalize_api_key(api_key_data)
    return (
        api_key_dict["id"],
        api_key_dict["key_hash"],
        api_key_dict["owner"],
        api_key_dict["can_create_entries"],
        api_key_dict["note"],
    )


def convert_api_key_to_dict(api_key_tuple: sqlite3.Row | tuple) -> dict:
    api_key_dict = {
        "id": api_key_tuple[0],
        "key_hash": api_key_tuple[1],
        "owner": api_key_tuple[2],
        "can_create_entries": api_key_tuple[3],
        "note": api_key_tuple[4],
    }
    return normalize_api_key(api_key_dict)


# endregion
