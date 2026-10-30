from __future__ import annotations

import hashlib
import logging
import sqlite3
import time

import rfc8785

import quasilattice
import quasilattice.database.api_keys
import quasilattice.database.read_access
import quasilattice.database.write_access

logger = logging.getLogger("quasilattice")


def read_user(cursor: sqlite3.Cursor, user: str) -> sqlite3.Row | None:
    cursor.execute(
        "SELECT * FROM users WHERE user = ? ORDER BY timestamp DESC LIMIT 1",
        (user,),
    )
    return cursor.fetchone()


def read_users(cursor: sqlite3.Cursor) -> list[sqlite3.Row]:
    cursor.execute("SELECT * FROM users WHERE 1=1")
    return cursor.fetchall()


def write_user(cursor: sqlite3.Cursor, user_data: dict | sqlite3.Row | tuple):
    if isinstance(user_data, dict):
        user_data = convert_user_to_tuple(user_data)
    cursor.execute(
        """
        INSERT OR REPLACE INTO users VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        user_data,
    )
    if (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        # delete outdated rows
        cursor.execute(
            """
            DELETE FROM users AS users1
            WHERE users1.timestamp < (
                SELECT MAX(timestamp) FROM users WHERE user = users1.user
            )
            """
        )


def delete_user(
    cursor: sqlite3.Cursor,
    user: str,
    edited_by: str,
    delete_api_keys: bool = False,
    delete_access: bool = False,
):
    user_data = read_user(cursor, user)
    if user_data is None or user_data["is_deleted"]:
        return  # user already deleted
    if delete_api_keys:
        cursor.execute(
            "SELECT DISTINCT id FROM api_keys WHERE owner = ?",
            (user,),
        )
        # delete all api keys
        for row in cursor.fetchall():
            quasilattice.database.api_keys.delete_api_key(cursor, row["id"], edited_by, delete_access)
    if delete_access:
        cursor.execute(
            "SELECT DISTINCT entry_hash, entry_uuid FROM read_access WHERE read_access = ?",
            (user,),
        )
        # remove all read access granted to this user
        for read_access_row in cursor.fetchall():
            if read_access_row["entry_uuid"] is not None:
                quasilattice.database.read_access.remove_read_access_by_uuid(
                    cursor, read_access_row["entry_uuid"], user, edited_by
                )
            elif read_access_row["entry_hash"] is not None:
                quasilattice.database.read_access.remove_read_access_by_hash(
                    cursor, read_access_row["entry_hash"], user, edited_by
                )
        cursor.execute(
            "SELECT DISTINCT entry_hash, entry_uuid FROM write_access WHERE write_access = ?",
            (user,),
        )
        # remove all write access granted to this user
        for write_access_row in cursor.fetchall():
            if write_access_row["entry_uuid"] is not None:
                quasilattice.database.write_access.remove_write_access_by_uuid(
                    cursor, write_access_row["entry_uuid"], user, edited_by
                )
            elif write_access_row["entry_hash"] is not None:
                quasilattice.database.write_access.remove_write_access_by_hash(
                    cursor, write_access_row["entry_hash"], user, edited_by
                )
    write_user(
        cursor,
        {
            "user": user_data["user"],
            "hashed_password": user_data["hashed_password"],
            "timestamp": time.time(),
            "edited_by": edited_by,
            "created_by": user_data["created_by"],
            "is_deleted": True,
            "is_admin": user_data["is_admin"],
            "can_create_entries": user_data["can_create_entries"],
        },
    )


def normalize_user(user_data: dict | sqlite3.Row | tuple) -> dict:
    if isinstance(user_data, tuple):
        return convert_user_to_dict(user_data)
    return {
        "user": str(user_data["user"]),
        "hashed_password": str(user_data["hashed_password"])
        if user_data["hashed_password"] is not None
        else None,
        "timestamp": float(user_data["timestamp"]),
        "edited_by": str(user_data["edited_by"]),
        "created_by": str(user_data["created_by"])
        if user_data["created_by"] is not None
        else None,
        "is_deleted": bool(user_data["is_deleted"]),
        "is_admin": bool(user_data["is_admin"]),
        "can_create_entries": bool(user_data["can_create_entries"]),
    }


def calculate_user_hash(user_data: dict | sqlite3.Row | tuple) -> bytes:
    hashable_dict = normalize_user(user_data)
    hashable_bytes = rfc8785.dumps(hashable_dict)
    return hashlib.sha256(hashable_bytes).digest()


def convert_user_to_tuple(user_data: dict | sqlite3.Row):
    user_dict = normalize_user(user_data)
    return (
        user_dict["user"],
        user_dict["hashed_password"],
        user_dict["timestamp"],
        user_dict["edited_by"],
        user_dict["created_by"],
        user_dict["is_deleted"],
        user_dict["is_admin"],
        user_dict["can_create_entries"],
        calculate_user_hash(user_dict),
    )


def convert_user_to_dict(user_tuple: sqlite3.Row | tuple) -> dict:
    user_dict = {
        "user": user_tuple[0],
        "hashed_password": user_tuple[1],
        "timestamp": user_tuple[2],
        "edited_by": user_tuple[3],
        "created_by": user_tuple[4],
        "is_deleted": user_tuple[5],
        "is_admin": user_tuple[6],
        "can_create_entries": user_tuple[7],
    }
    return normalize_user(user_dict)