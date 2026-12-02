from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger("quasilattice")


def read_user(cursor: sqlite3.Cursor, user_name: str) -> sqlite3.Row | None:
    cursor.execute(
        "SELECT * FROM users WHERE name = ?",
        (user_name,),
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
        INSERT OR REPLACE INTO users VALUES(?, ?, ?, ?)
        """,
        user_data,
    )


def delete_user(cursor: sqlite3.Cursor, user_name: str):
    cursor.execute(
        "DELETE FROM users WHERE name = ?",
        (user_name,),
    )


def normalize_user(user_data: dict | sqlite3.Row | tuple) -> dict:
    if isinstance(user_data, tuple):
        return convert_user_to_dict(user_data)
    return {
        "user": str(user_data["user"]),
        "password_hash": str(user_data["password_hash"])
        if user_data["password_hash"] is not None
        else None,
        "is_admin": bool(user_data["is_admin"]),
        "can_create_entries": bool(user_data["can_create_entries"]),
    }


def convert_user_to_tuple(user_data: dict | sqlite3.Row):
    user_dict = normalize_user(user_data)
    return (
        user_dict["user"],
        user_dict["password_hash"],
        user_dict["is_admin"],
        user_dict["can_create_entries"],
    )


def convert_user_to_dict(user_tuple: sqlite3.Row | tuple) -> dict:
    user_dict = {
        "user": user_tuple[0],
        "password_hash": user_tuple[1],
        "is_admin": user_tuple[2],
        "can_create_entries": user_tuple[3],
    }
    return normalize_user(user_dict)
