from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import logging
import math
import numbers
import os
import random
import sqlite3
import time
import typing
import uuid

import msgpack
import rfc8785
import zstandard

import quasilattice

CURRENT_SCHEMA_VERSION = 1

logger = logging.getLogger("quasilattice")


def validate_database(db_path=None):
    try:
        if db_path is None:
            db_path = quasilattice.config["quasilattice"]["database_path"]
        logger.debug(f"Validating database at {db_path}")
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    except KeyError:
        logger.critical("Config not loaded! You must call quasilattice.init() first")
        if logger.getEffectiveLevel() <= 10:
            raise
        return
    except PermissionError:
        logger.critical("Permission denied while creating the database directory")
        if logger.getEffectiveLevel() <= 10:
            raise
        return
    except OSError:
        logger.critical("Failed to create database directory")
        if logger.getEffectiveLevel() <= 10:
            raise
        return
    try:
        with connection(db_path) as sql_connection:
            sql_cursor = sql_connection.cursor()

            # enforce foreign key constraints (off by default in sqlite)
            sql_cursor.execute("PRAGMA foreign_keys = ON;")

            # create info table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='info';"""
            )
            if sql_cursor.fetchone() is None:
                sql_cursor.execute(
                    "CREATE TABLE info(key TEXT PRIMARY KEY NOT NULL, value TEXT)"
                )
                sql_cursor.execute(
                    "INSERT OR REPLACE INTO info VALUES(?, ?) ",
                    ("quasilattice_version_when_created", quasilattice.__version__),
                )
                sql_cursor.execute(
                    "INSERT OR REPLACE INTO info VALUES(?, ?) ",
                    ("quasilattice_version", quasilattice.__version__),
                )
                sql_cursor.execute(
                    "INSERT OR REPLACE INTO info VALUES(?, ?) ",
                    ("database_schema_version", CURRENT_SCHEMA_VERSION),
                )

            # create users table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='users';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE users (
                        user TEXT NOT NULL,
                        hashed_password TEXT,
                        timestamp FLOAT NOT NULL,
                        edited_by TEXT,
                        created_by TEXT,
                        is_deleted INTEGER NOT NULL,
                        is_admin INTEGER NOT NULL,
                        can_create_entries INTEGER NOT NULL,
                        hash BLOB NOT NULL,
                        PRIMARY KEY (user, timestamp)
                    )""")

            # create api_keys table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='api_keys';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE api_keys (
                        id TEXT NOT NULL,
                        hashed_key TEXT NOT NULL,
                        timestamp FLOAT NOT NULL,
                        owner TEXT NOT NULL,
                        is_deleted INTEGER NOT NULL,
                        can_create_entries INTEGER NOT NULL,
                        note TEXT,
                        hash BLOB NOT NULL,
                        PRIMARY KEY (id, timestamp)
                    )""")
                sql_cursor.execute("""
                    CREATE INDEX index_api_keys_owner_time ON api_keys(owner, timestamp DESC);
                """)

            # create entries table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='entries';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE entries (
                        hash BLOB PRIMARY KEY NOT NULL,
                        uuid BLOB,
                        timestamp FLOAT,
                        data BLOB,
                        data_zstd BLOB,
                        read_access TEXT,
                        CHECK (data IS NULL OR data_zstd IS NULL)
                    )""")
                sql_cursor.execute("""
                    CREATE INDEX IF NOT EXISTS index_entries_uuid_time_hash ON entries(uuid, timestamp DESC, hash DESC)
                """)
                sql_cursor.execute("""
                    CREATE INDEX IF NOT EXISTS index_entries_access_uuid_time_hash ON entries(read_access, uuid, timestamp DESC, hash DESC)
                """)
                sql_cursor.execute("""
                    CREATE INDEX IF NOT EXISTS index_entries_access_hash_time ON entries(read_access, hash DESC)
                """)

            # create edit_log table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='edit_log';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE edit_log (
                        entry_hash BLOB NOT NULL,
                        entry_uuid BLOB,
                        is_deletion INTEGER NOT NULL,
                        timestamp FLOAT NOT NULL,
                        edited_by TEXT,
                        api_key_id TEXT,
                        hash BLOB NOT NULL,
                        read_access TEXT,
                        PRIMARY KEY (entry_hash, timestamp)
                    )""")
                sql_cursor.execute("""
                    CREATE INDEX index_edit_log_entry_uuid_time_hash
                    ON edit_log(entry_uuid, timestamp DESC, is_deletion ASC, entry_hash DESC);
                """)
                sql_cursor.execute("""
                    CREATE INDEX index_edit_log_entry_time_hash
                    ON edit_log(timestamp DESC, is_deletion ASC, entry_hash DESC);
                """)

            # create aliases table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='aliases';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE aliases (
                        entry_hash BLOB,
                        entry_uuid BLOB,
                        alias TEXT NOT NULL,
                        timestamp FLOAT NOT NULL,
                        edited_by TEXT,
                        api_key_id TEXT,
                        hash BLOB NOT NULL,
                        read_access TEXT,
                        PRIMARY KEY (alias, timestamp)
                        CHECK (entry_uuid IS NULL OR entry_hash IS NULL)
                    )""")
                sql_cursor.execute(
                    "CREATE INDEX index_aliases_entry_uuid ON aliases(entry_uuid, timestamp)"
                )
                sql_cursor.execute(
                    "CREATE INDEX index_aliases_entry_hash ON aliases(entry_hash, timestamp)"
                )

            # create read_access table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='read_access';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE read_access (
                        entry_hash BLOB,
                        entry_uuid BLOB,
                        read_access TEXT,
                        timestamp FLOAT NOT NULL,
                        edited_by TEXT,
                        api_key_id TEXT,
                        hash BLOB NOT NULL,
                        PRIMARY KEY (entry_hash, entry_uuid, timestamp, read_access),
                        CHECK (
                            (entry_uuid IS NOT NULL AND entry_hash IS NULL)
                            OR (entry_uuid IS NULL AND entry_hash IS NOT NULL)
                        )
                    )""")
                sql_cursor.execute(
                    "CREATE INDEX index_read_access_read_access ON read_access(read_access)"
                )
                sql_cursor.execute(
                    "CREATE INDEX index_read_access_timestamp ON read_access(timestamp)"
                )

            # create write_access table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='write_access';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE write_access (
                        entry_hash BLOB,
                        entry_uuid BLOB,
                        write_access TEXT,
                        timestamp FLOAT NOT NULL,
                        edited_by TEXT,
                        api_key_id TEXT,
                        hash BLOB NOT NULL,
                        PRIMARY KEY (entry_hash, entry_uuid, timestamp, write_access),
                        CHECK (
                            (entry_uuid IS NOT NULL AND entry_hash IS NULL)
                            OR (entry_uuid IS NULL AND entry_hash IS NOT NULL)
                        )
                    )""")
                sql_cursor.execute(
                    "CREATE INDEX index_write_access_write_access ON write_access(write_access)"
                )
                sql_cursor.execute(
                    "CREATE INDEX index_write_access_timestamp ON write_access(timestamp)"
                )

            # create referenced_files table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='referenced_files';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE referenced_files (
                        file_hash BLOB PRIMARY KEY NOT NULL,
                        time_file_modified INTEGER,
                        referenced_file_path TEXT
                    )""")

            # create metadata_tree table
            sql_cursor.execute(
                """SELECT name FROM sqlite_master WHERE type='table' AND name='metadata_tree';"""
            )
            if sql_cursor.fetchone() == None:
                sql_cursor.execute("""
                    CREATE TABLE metadata_tree (
                        uuid BLOB PRIMARY KEY,
                        entry_hash BLOB NOT NULL,
                        timestamp FLOAT,
                        key TEXT NOT NULL,
                        value TEXT,
                        parent_uuid BLOB,
                        read_access TEXT,
                        FOREIGN KEY (parent_uuid) REFERENCES metadata_tree(uuid)
                    )""")
                sql_cursor.execute("""
                    CREATE INDEX index_metadata_tree_entry_hash_key ON metadata_tree(entry_hash, key)
                """)
                sql_cursor.execute("""
                    CREATE INDEX index_metadata_tree_entry_key_hash ON metadata_tree(key, entry_hash)
                """)

            update_info(sql_cursor)

            sql_connection.commit()
    except PermissionError:
        logger.critical("Permission denied while validating database")
        if logger.getEffectiveLevel() <= 10:
            raise
        return
    except OSError:
        logger.critical("Failed to validate database")
        if logger.getEffectiveLevel() <= 10:
            raise
        return
    logger.debug("Database validated successfully!")


@contextlib.contextmanager
def connection(db_path=None):
    """Yields an sqlite3 connection to access the quasilattice database."""
    try:
        if db_path is None:
            db_path = quasilattice.config["quasilattice"]["database_path"]
    except KeyError:
        logger.critical("Config not loaded! You must call quasilattice.init() first")
        raise
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON;")
        yield connection
    finally:
        connection.close()


# region info
def update_info(cursor: sqlite3.Cursor):
    """Updates and reads from the info table."""
    cursor.execute(
        "SELECT * FROM info WHERE key = ?",
        ("database_schema_version",),
    )
    database_schema_version_row = cursor.fetchone()
    if database_schema_version_row is None or database_schema_version_row[
        "value"
    ] != str(CURRENT_SCHEMA_VERSION):  # mismatching schema version
        found = (
            None
            if database_schema_version_row is None
            else database_schema_version_row["value"]
        )
        if int(found) < CURRENT_SCHEMA_VERSION:
            # update schema version
            cursor.execute(
                "INSERT OR REPLACE INTO info VALUES(?, ?) ",
                ("database_schema_version", CURRENT_SCHEMA_VERSION),
            )
        else:
            # schema version from the future!!
            logger.critical(
                f"Expected database schema version {CURRENT_SCHEMA_VERSION}, found {found}"
            )
            raise RuntimeError(
                f"Expected database schema version {CURRENT_SCHEMA_VERSION}, found {found}"
            )
    cursor.execute(
        "INSERT OR REPLACE INTO info VALUES(?, ?) ",
        ("quasilattice_version", quasilattice.__version__),
    )
    cursor.execute(
        "SELECT * FROM info WHERE key = ?",
        ("current_default_alias_length",),
    )
    new_default_alias_length_row = cursor.fetchone()
    if new_default_alias_length_row is not None:
        quasilattice.current_default_alias_length = max(
            int(new_default_alias_length_row["value"]),
            quasilattice.current_default_alias_length,
        )
    cursor.execute(
        "INSERT OR REPLACE INTO info VALUES(?, ?) ",
        ("current_default_alias_length", quasilattice.current_default_alias_length),
    )
    logger.debug("Database info updated!")


# endregion


# region users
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
            delete_api_key(cursor, row["id"], edited_by, delete_access)
    if delete_access:
        cursor.execute(
            "SELECT DISTINCT entry_hash, entry_uuid FROM read_access WHERE read_access = ?",
            (user,),
        )
        # remove all read access granted to this user
        for read_access_row in cursor.fetchall():
            if read_access_row["entry_uuid"] is not None:
                remove_read_access_by_uuid(
                    cursor, read_access_row["entry_uuid"], user, edited_by
                )
            elif read_access_row["entry_hash"] is not None:
                remove_read_access_by_hash(
                    cursor, read_access_row["entry_hash"], user, edited_by
                )
        cursor.execute(
            "SELECT DISTINCT entry_hash, entry_uuid FROM write_access WHERE write_access = ?",
            (user,),
        )
        # remove all write access granted to this user
        for write_access_row in cursor.fetchall():
            if write_access_row["entry_uuid"] is not None:
                remove_write_access_by_uuid(
                    cursor, write_access_row["entry_uuid"], user, edited_by
                )
            elif write_access_row["entry_hash"] is not None:
                remove_write_access_by_hash(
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


# endregion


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
                remove_read_access_by_uuid(
                    cursor, read_access_row["entry_uuid"], api_key_id, edited_by
                )
            elif read_access_row["entry_hash"] is not None:
                remove_read_access_by_hash(
                    cursor, read_access_row["entry_hash"], api_key_id, edited_by
                )
        cursor.execute(
            "SELECT * FROM write_access WHERE write_access = ?",
            (api_key_id,),
        )
        # remove all write access granted to this api_key
        for write_access_row in cursor.fetchall():
            if write_access_row["entry_uuid"] is not None:
                remove_write_access_by_uuid(
                    cursor, write_access_row["entry_uuid"], api_key_id, edited_by
                )
            elif write_access_row["entry_hash"] is not None:
                remove_write_access_by_hash(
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


# region entries
def read_entry_by_uuid(
    cursor: sqlite3.Cursor, entry_uuid: bytes
) -> dict | list | str | float | int | bool | bytes | None:
    """Returns the most recent (not deleted) version of an entry or None."""
    # TODO: add auth
    entry_row = read_entry_row_by_uuid(cursor, entry_uuid)
    if entry_row is None:
        return None
    return parse_entry_row(entry_row)


def read_entry_row_by_uuid(
    cursor: sqlite3.Cursor, entry_uuid: bytes, include_deleted: bool = False
) -> sqlite3.Row | None:
    """Returns the most recent (not deleted) version of an entry row or None."""
    # TODO: add auth
    if include_deleted or (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        cursor.execute(
            """
            SELECT entries.*
            FROM edit_log
            JOIN entries ON entries.hash = edit_log.entry_hash
            WHERE edit_log.entry_uuid = ?
              AND edit_log.is_deletion = 0
            ORDER BY edit_log.timestamp DESC, edit_log.entry_hash DESC
            LIMIT 1
            """,
            (entry_uuid,),
        )
    else:
        cursor.execute(
            """
            SELECT entries.*
            FROM edit_log
            JOIN entries ON entries.hash = edit_log.entry_hash
            WHERE edit_log.entry_uuid = ?
              AND edit_log.is_deletion = 0
              AND edit_log.timestamp = (
                  SELECT MAX(timestamp)
                  FROM edit_log AS latest
                  WHERE latest.entry_hash = edit_log.entry_hash
              )
            ORDER BY edit_log.timestamp DESC, edit_log.entry_hash DESC
            LIMIT 1
            """,
            (entry_uuid,),
        )
    return cursor.fetchone()


def read_entry_by_hash(
    cursor: sqlite3.Cursor, entry_hash: bytes, include_deleted: bool = False
) -> dict | list | str | float | int | bool | bytes | None:
    """Returns a (not deleted) entry by hash or None."""
    # TODO: add auth
    entry_row = read_entry_row_by_hash(cursor, entry_hash, include_deleted)
    if entry_row is None:
        return None
    return parse_entry_row(entry_row)


def read_entry_row_by_hash(
    cursor: sqlite3.Cursor, entry_hash: bytes, include_deleted: bool = False
) -> sqlite3.Row | None:
    """Returns a (not deleted) entry row by hash or None."""
    # TODO: add auth
    if include_deleted or (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        cursor.execute(
            "SELECT * FROM entries WHERE ( hash = ? ) OR ( SUBSTR(hash,1,16) = ? ) OR ( SUBSTR(hash,17,16) = ? )",
            (entry_hash,entry_hash,entry_hash),
        )
    else:
        cursor.execute(
            """
            SELECT *
            FROM entries
            WHERE (( hash = ? ) OR ( SUBSTR(hash,1,16) = ? ) OR ( SUBSTR(hash,17,16) = ? ))
              AND (
                SELECT is_deletion
                FROM edit_log
                WHERE ( entry_hash = ? ) OR ( SUBSTR(entry_hash,1,16) = ? ) OR ( SUBSTR(entry_hash,17,16) = ? )
                ORDER BY timestamp DESC, is_deletion ASC, entry_hash DESC
                LIMIT 1
              ) = 0
            """,
            (entry_hash, entry_hash, entry_hash, entry_hash, entry_hash, entry_hash),
        )
    return cursor.fetchone()


def read_entry_by_id(
    cursor: sqlite3.Cursor,
    entry_id: uuid.UUID | str | bytes,
    include_deleted: bool = False,
) -> dict | list | str | float | int | bool | bytes | None:
    """Returns a (not deleted) entry by alias or None."""
    # TODO: add auth
    entry_row = read_entry_row_by_id(cursor, entry_id, include_deleted)
    if entry_row is None:
        return None
    return parse_entry_row(entry_row)


def read_entry_row_by_id(
    cursor: sqlite3.Cursor,
    entry_id: uuid.UUID | str | bytes,
    include_deleted: bool = False,
) -> sqlite3.Row | None:
    """Returns a (not deleted) entry row by alias or None."""
    # TODO: add auth
    if isinstance(entry_id, uuid.UUID):
        entry_id = entry_id.bytes
    if isinstance(entry_id, str):
        entry_id = resolve_entry_alias(cursor, entry_id)
    if len(entry_id) == 16:
        entry_row = read_entry_row_by_uuid(cursor, entry_id, include_deleted)
        if entry_row is not None:
            return entry_row
    return read_entry_row_by_hash(cursor, entry_id, include_deleted)


def read_entries_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuids: list[bytes],
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | int | float | bool | bytes]:
    """Returns a list of the most recent (not deleted) versions of multiple entries."""
    # TODO: add auth
    return {
        str(uuid.UUID(bytes=row["uuid"])): parse_entry_row(row)
        for row in read_entry_rows_by_uuid(
            cursor,
            entry_uuids,
            limit,
            include_deleted,
        )
    }


def read_entry_rows_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuids: list[bytes],
    limit: int = 500,
    include_deleted: bool = False,
    order_by_hash: bool = False,
) -> list[sqlite3.Row]:
    """Returns a list of the most recent (not deleted) versions of multiple entry rows."""
    # TODO: add auth
    if not entry_uuids:
        return []

    if include_deleted or (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        cursor.execute(
            f"""
            SELECT entries.*
            FROM edit_log
            JOIN entries ON entries.hash = edit_log.entry_hash
            WHERE edit_log.entry_uuid IN ({",".join("?" for entry_uuid in entry_uuids)})
              AND edit_log.is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                SELECT latest.timestamp, latest.entry_hash
                FROM edit_log AS latest
                WHERE latest.entry_uuid = edit_log.entry_uuid
                  AND latest.is_deletion = 0
                ORDER BY latest.timestamp DESC, latest.entry_hash DESC
                LIMIT 1
              )
            ORDER BY {"entries.hash DESC" if order_by_hash else "entries.timestamp DESC, entries.hash DESC"}
            LIMIT ?
            """,
            (*entry_uuids, limit),
        )
    else:
        cursor.execute(
            f"""
            WITH latest_per_hash AS (
                SELECT entry_hash, entry_uuid, timestamp
                FROM edit_log
                WHERE entry_uuid IN ({",".join("?" for entry_uuid in entry_uuids)})
                  AND is_deletion = 0
                  AND timestamp = (
                      SELECT MAX(timestamp)
                      FROM edit_log AS edit_log2
                      WHERE edit_log2.entry_hash = edit_log.entry_hash
                  )
            )
            SELECT entries.*
            FROM latest_per_hash
            JOIN entries ON entries.hash = latest_per_hash.entry_hash
            WHERE (latest_per_hash.timestamp, latest_per_hash.entry_hash) = (
                SELECT latest.timestamp, latest.entry_hash
                FROM latest_per_hash AS latest
                WHERE latest.entry_uuid = latest_per_hash.entry_uuid
                ORDER BY latest.timestamp DESC, latest.entry_hash DESC
                LIMIT 1
            )
            ORDER BY {"entries.hash DESC" if order_by_hash else "entries.timestamp DESC, entries.hash DESC"}
            LIMIT ?
            """,
            (*entry_uuids, limit),
        )

    return cursor.fetchall()


def read_entries_by_hash(
    cursor: sqlite3.Cursor,
    entry_hashes: list[bytes],
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    """Returns a dictionary of multiple (not deleted) entries by hashes."""
    # TODO: add auth
    return {
        bytes(row["hash"]).hex(): parse_entry_row(row)
        for row in read_entry_rows_by_hash(
            cursor,
            entry_hashes,
            limit,
            include_deleted,
        )
    }


def read_entry_rows_by_hash(
    cursor: sqlite3.Cursor,
    entry_hashes: list[bytes],
    limit: int = 500,
    include_deleted: bool = False,
    order_by_hash: bool = False,
) -> list[sqlite3.Row]:
    """Returns a list of multiple (not deleted) entry rows by hash."""
    # TODO: add auth
    if not entry_hashes:
        return []

    if include_deleted or (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        cursor.execute(
            f"""
            SELECT * FROM entries
            WHERE (( hash IN ({",".join("?" for entry_uuid in entry_hashes)}) ) 
                OR ( SUBSTR(hash,1,16) IN ({",".join("?" for entry_uuid in entry_hashes)}) ) 
                OR ( SUBSTR(hash,17,16) IN ({",".join("?" for entry_uuid in entry_hashes)}) ))
            ORDER BY {"hash DESC" if order_by_hash else "timestamp DESC, hash DESC"}
            LIMIT ?
            """,
            (*entry_hashes, *entry_hashes, *entry_hashes, limit),
        )
    else:
        cursor.execute(
            f"""
            SELECT entries.*
            FROM edit_log
            JOIN entries ON entries.hash = edit_log.entry_hash
            WHERE (( edit_log.entry_hash IN ({",".join("?" for entry_uuid in entry_hashes)}) ) 
                OR ( SUBSTR(edit_log.entry_hash,1,16) IN ({",".join("?" for entry_uuid in entry_hashes)}) ) 
                OR ( SUBSTR(edit_log.entry_hash,17,16) IN ({",".join("?" for entry_uuid in entry_hashes)}) ))
                AND edit_log.is_deletion = 0
                AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT latest.timestamp, latest.entry_hash
                    FROM edit_log AS latest
                    WHERE latest.entry_hash = edit_log.entry_hash
                    ORDER BY latest.timestamp DESC, latest.entry_hash DESC
                    LIMIT 1
                )
            ORDER BY {"entries.hash DESC" if order_by_hash else "entries.timestamp DESC, entries.hash DESC"}
            LIMIT ?
            """,
            (*entry_hashes, *entry_hashes, *entry_hashes, limit),
        )

    return cursor.fetchall()


def read_entries_by_ids(
    cursor: sqlite3.Cursor,
    entry_ids: typing.Iterable[uuid.UUID | str | bytes],
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    """Returns a (not deleted) entry by alias or None."""
    # TODO: add auth
    entry_ids = resolve_entry_aliases(cursor, entry_ids, limit)
    entry_uuids = [id for id in set(entry_ids.values()) if len(id) == 16]
    entry_hashes = [id for id in set(entry_ids.values()) if len(id) == 32 or len(id) == 16]
    entries = {
        bytes(row["uuid"]): parse_entry_row(row)
        for row in read_entry_rows_by_uuid(
            cursor,
            entry_uuids,
            limit,
            include_deleted,
        )
    } | {
        bytes(row["hash"]): parse_entry_row(row)
        for row in read_entry_rows_by_hash(
            cursor,
            entry_hashes,
            limit,
            include_deleted,
        )
    }
    return {alias: entries[entry_id] for alias, entry_id in entry_ids}


def read_all_entries(
    cursor: sqlite3.Cursor,
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    """Returns a dict of multiple (not deleted) entries by hashes."""
    # TODO: add auth
    return {
        bytes(row["hash"]).hex(): parse_entry_row(row)
        for row in read_all_entry_rows(cursor, limit, include_deleted)
    }


def read_all_entry_rows(
    cursor: sqlite3.Cursor,
    limit: int = 500,
    include_deleted: bool = False,
    order_by_hash: bool = False,
) -> list[sqlite3.Row]:
    """Returns a list of multiple (not deleted) entry rows by hash."""
    # TODO: add auth
    if include_deleted or (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        cursor.execute(
            f"""
            SELECT * FROM entries
            ORDER BY {"hash DESC" if order_by_hash else "timestamp DESC, hash DESC"}
            LIMIT ?
            """,
            (limit,),
        )
    else:
        cursor.execute(
            f"""
            SELECT entries.*
            FROM edit_log
            JOIN entries ON entries.hash = edit_log.entry_hash
            WHERE edit_log.is_deletion = 0
                AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT latest.timestamp, latest.entry_hash
                    FROM edit_log AS latest
                    WHERE latest.entry_hash = edit_log.entry_hash
                    ORDER BY latest.timestamp DESC, latest.entry_hash DESC
                    LIMIT 1
                )
            ORDER BY {"entries.hash DESC" if order_by_hash else "entries.timestamp DESC, entries.hash DESC"}
            LIMIT ?
            """,
            (limit,),
        )

    return cursor.fetchall()


def read_entry_versions(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    """Returns a dict of all (not deleted) entry versions for a given uuid."""
    # TODO: add auth
    return {
        bytes(row["hash"]).hex(): parse_entry_row(row)
        for row in read_entry_version_rows(cursor, entry_uuid, limit, include_deleted)
    }


def read_entry_version_rows(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    limit: int = 500,
    include_deleted: bool = False,
    order_by_hash: bool = False,
) -> list[sqlite3.Row]:
    """Returns a list of all (not deleted) entry version rows."""
    # TODO: add auth
    if include_deleted or (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        cursor.execute(
            f"""
            SELECT * FROM entries
            WHERE uuid = ?
            ORDER BY {"hash DESC" if order_by_hash else "timestamp DESC, hash DESC"}
            LIMIT ?
            """,
            (entry_uuid, limit),
        )
    else:
        cursor.execute(
            f"""
            SELECT entries.*
            FROM edit_log
            JOIN entries ON entries.hash = edit_log.entry_hash
            WHERE edit_log.entry_uuid = ?
              AND edit_log.is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT latest.timestamp, latest.entry_hash
                    FROM edit_log AS latest
                    WHERE latest.entry_hash = edit_log.entry_hash
                    ORDER BY latest.timestamp DESC
                    LIMIT 1
              )
            ORDER BY {"entries.hash DESC" if order_by_hash else "entries.timestamp DESC, entries.hash DESC"}
            LIMIT ?
            """,
            (entry_uuid, limit),
        )

    return cursor.fetchall()


def read_entry_uuids(cursor: sqlite3.Cursor, limit: int = 500) -> list[bytes]:
    # TODO: add auth
    cursor.execute(
        """
            SELECT DISTINCT uuid FROM entries
            ORDER BY uuid ASC
            LIMIT ?
            """,
        (limit,),
    )
    rows = cursor.fetchall()
    return [row["uuid"] for row in rows if row["uuid"] is not None]


def read_entry_hashes(cursor: sqlite3.Cursor, limit: int = 500) -> list[bytes]:
    # TODO: add auth
    cursor.execute(
        """
            SELECT DISTINCT hash FROM entries
            ORDER BY hash ASC
            LIMIT ?
            """,
        (limit,),
    )
    rows = cursor.fetchall()
    return [row["hash"] for row in rows if row["hash"] is not None]


def read_entry_hash(cursor: sqlite3.Cursor, entry_uuid: bytes) -> bytes | None:
    """Returns the hash of the most recent (not deleted) version of an entry or None."""
    # TODO: add auth
    row = read_entry_row_by_uuid(cursor, entry_uuid)
    return row["hash"] if row is not None else None


def read_entry_version_hashes(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    limit: int = 500,
    include_deleted: bool = False,
    order_by_hash: bool = False,
) -> list[bytes]:
    """Returns a list of hashes of all (not deleted) entry versions."""
    # TODO: add auth
    return [
        row["hash"]
        for row in read_entry_version_rows(
            cursor, entry_uuid, limit, include_deleted, order_by_hash
        )
    ]


def read_entry_hashes_after_time(
    cursor: sqlite3.Cursor,
    after_timestamp: float,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[bytes]:
    # TODO: add auth
    if include_deleted:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE timestamp > ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
            ORDER BY timestamp ASC, entry_hash DESC
            LIMIT ?
            """,
            (after_timestamp, limit),
        )
    else:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE timestamp > ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
              AND (
                    SELECT latest.is_deletion
                    FROM edit_log AS latest
                    WHERE latest.entry_hash = edit_log.entry_hash
                    ORDER BY latest.timestamp DESC
                    LIMIT 1
              ) = 0
            ORDER BY timestamp ASC, entry_hash DESC
            LIMIT ?
            """,
            (after_timestamp, limit),
        )

    return [row["entry_hash"] for row in cursor.fetchall()]


def read_entry_rows_after_time(
    cursor: sqlite3.Cursor,
    after_timestamp: float,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[sqlite3.Row]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_after_time(
        cursor, after_timestamp, limit, include_deleted
    )
    return read_entry_rows_by_hash(cursor, entry_hashes, limit, include_deleted)


def read_entries_after_time(
    cursor: sqlite3.Cursor,
    after_timestamp: float,
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_after_time(
        cursor, after_timestamp, limit, include_deleted
    )
    return read_entries_by_hash(cursor, entry_hashes, limit, include_deleted)


def read_entry_hashes_before_time(
    cursor: sqlite3.Cursor,
    before_timestamp: float,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[bytes]:
    # TODO: add auth
    if include_deleted:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE timestamp < ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
            ORDER BY timestamp DESC, entry_hash DESC
            LIMIT ?
            """,
            (before_timestamp, limit),
        )
    else:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE timestamp < ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
              AND (
                    SELECT latest.is_deletion
                    FROM edit_log AS latest
                    WHERE latest.entry_hash = edit_log.entry_hash
                    ORDER BY latest.timestamp DESC
                    LIMIT 1
              ) = 0
            ORDER BY timestamp DESC, entry_hash DESC
            LIMIT ?
            """,
            (before_timestamp, limit),
        )

    return [row["entry_hash"] for row in cursor.fetchall()]


def read_entry_rows_before_time(
    cursor: sqlite3.Cursor,
    before_timestamp: float,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[sqlite3.Row]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_before_time(
        cursor, before_timestamp, limit, include_deleted
    )
    return read_entry_rows_by_hash(cursor, entry_hashes, limit, include_deleted)


def read_entries_before_time(
    cursor: sqlite3.Cursor,
    before_timestamp: float,
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_before_time(
        cursor, before_timestamp, limit, include_deleted
    )
    return read_entries_by_hash(cursor, entry_hashes, limit, include_deleted)


def read_entry_hashes_after_hash(
    cursor: sqlite3.Cursor,
    after_hash: bytes,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[bytes]:
    # TODO: add auth
    if include_deleted:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE entry_hash > ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
            ORDER BY entry_hash ASC
            LIMIT ?
            """,
            (after_hash, limit),
        )
    else:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE entry_hash > ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
              AND (
                    SELECT latest.is_deletion
                    FROM edit_log AS latest
                    WHERE latest.entry_hash = edit_log.entry_hash
                    ORDER BY latest.timestamp DESC
                    LIMIT 1
              ) = 0
            ORDER BY entry_hash ASC
            LIMIT ?
            """,
            (after_hash, limit),
        )

    return [row["entry_hash"] for row in cursor.fetchall()]


def read_entry_rows_after_hash(
    cursor: sqlite3.Cursor,
    after_hash: bytes,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[sqlite3.Row]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_after_hash(
        cursor, after_hash, limit, include_deleted
    )
    return read_entry_rows_by_hash(cursor, entry_hashes, limit, include_deleted)


def read_entries_after_hash(
    cursor: sqlite3.Cursor,
    after_hash: bytes,
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_after_hash(
        cursor, after_hash, limit, include_deleted
    )
    return read_entries_by_hash(cursor, entry_hashes, limit, include_deleted)


def read_entry_hashes_before_hash(
    cursor: sqlite3.Cursor,
    before_hash: bytes,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[bytes]:
    # TODO: add auth
    if include_deleted:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE entry_hash < ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
            ORDER BY entry_hash DESC
            LIMIT ?
            """,
            (before_hash, limit),
        )
    else:
        cursor.execute(
            """
            SELECT entry_hash
            FROM edit_log
            WHERE entry_hash < ?
              AND is_deletion = 0
              AND (edit_log.timestamp, edit_log.entry_hash) = (
                    SELECT oldest.timestamp, oldest.entry_hash
                    FROM edit_log AS oldest
                    WHERE oldest.entry_hash = edit_log.entry_hash
                      AND oldest.is_deletion = 0
                    ORDER BY oldest.timestamp ASC
                    LIMIT 1
              )
              AND (
                    SELECT latest.is_deletion
                    FROM edit_log AS latest
                    WHERE latest.entry_hash = edit_log.entry_hash
                    ORDER BY latest.timestamp DESC
                    LIMIT 1
              ) = 0
            ORDER BY entry_hash DESC
            LIMIT ?
            """,
            (before_hash, limit),
        )

    return [row["entry_hash"] for row in cursor.fetchall()]


def read_entry_rows_before_hash(
    cursor: sqlite3.Cursor,
    before_hash: bytes,
    limit: int = 500,
    include_deleted: bool = False,
) -> list[sqlite3.Row]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_before_hash(
        cursor, before_hash, limit, include_deleted
    )
    return read_entry_rows_by_hash(cursor, entry_hashes, limit, include_deleted)


def read_entries_before_hash(
    cursor: sqlite3.Cursor,
    before_hash: bytes,
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    # TODO: add auth
    entry_hashes = read_entry_hashes_before_hash(
        cursor, before_hash, limit, include_deleted
    )
    return read_entries_by_hash(cursor, entry_hashes, limit, include_deleted)


def entry_exists(
    cursor: sqlite3.Cursor,
    entry_id: uuid.UUID | str | bytes,
    include_deleted: bool = False,
) -> bool:
    # TODO: add auth
    if isinstance(entry_id, uuid.UUID):
        entry_id = entry_id.bytes
    elif isinstance(entry_id, str):
        entry_id = quasilattice.database.resolve_entry_alias(cursor, entry_id)
    cursor.execute(
        f"""
        SELECT 1
        FROM edit_log
        JOIN entries ON entries.hash = edit_log.entry_hash
        WHERE ((edit_log.entry_uuid = ? ) OR (edit_log.entry_hash = ?))
            AND edit_log.is_deletion = 0
      {
            '''AND edit_log.timestamp = (
            SELECT MAX(timestamp) FROM edit_log AS latest 
            WHERE latest.entry_hash = edit_log.entry_hash
            )'''
            if not include_deleted
            else ""
        }
        """,
        (entry_id,entry_id),
    )
    return cursor.fetchone() is not None


def read_entries_by_filter(
    cursor: sqlite3.Cursor,
    filter: str,
    limit: int = 500,
    include_outdated: bool = False,
    include_deleted: bool = False,
    require_read_access: bool = False,
    user: str | None = None,
    api_key_ids: list[str] | None = None,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    # TODO: add auth
    """Returns a list of all (not deleted and not outdated) entries that match the filter."""
    return {
        (
            bytes(row["hash"]).hex()
            if row["uuid"] is None or include_outdated
            else str(uuid.UUID(bytes=row["uuid"]))
        ): parse_entry_row(row)
        for row in read_entry_rows_by_filter(
            cursor,
            filter,
            limit,
            include_outdated,
            include_deleted,
            require_read_access,
            user,
            api_key_ids,
        )
    }


def read_entry_hashes_by_filter(
    cursor: sqlite3.Cursor,
    filter: str,
    limit: int = 500,
    include_outdated: bool = False,
    require_read_access: bool = False,
    user: str | None = None,
    api_key_ids: list[str] | None = None,
) -> list[sqlite3.Row]:
    auth_filter, auth_parameters = _generate_auth_filter(
        require_read_access, user, api_key_ids
    )
    parameters = []
    if include_outdated:
        sql_command = f"SELECT DISTINCT tree.entry_hash FROM metadata_tree AS tree WHERE {auth_filter} 1=1 "
        parameters.extend(auth_parameters)
    else:
        sql_command = f"""
        WITH hashes AS (
            SELECT DISTINCT entry_hash FROM metadata_tree WHERE {auth_filter} 1=1
        ),
        edit AS (
            SELECT
                hashes.entry_hash,
                (
                    SELECT entry_uuid
                    FROM edit_log
                    WHERE {auth_filter} entry_hash = hashes.entry_hash
                    LIMIT 1
                ) AS entry_uuid 
            FROM hashes
        )
        SELECT tree.entry_hash FROM hashes AS tree 
        JOIN edit ON edit.entry_hash = tree.entry_hash 
        WHERE {auth_filter} 1=1
        """
        parameters.extend(auth_parameters)
        parameters.extend(auth_parameters)
        parameters.extend(auth_parameters)
    conditions = _parse_entry_filter(filter)
    for path, op, value in conditions:
        sql_command += f"""
            AND EXISTS ( SELECT 1 FROM metadata_tree WHERE
            {auth_filter}
            entry_hash = tree.entry_hash AND key = ? """
        parameters.extend(auth_parameters)
        parameters.append(path[-1])
        if op != "exists":
            sql_command += "AND json_extract(value, '$')"
            if op == "lt":
                sql_command += " < "
            elif op == "lte":
                sql_command += " <= "
            elif op == "gt":
                sql_command += " > "
            elif op == "gte":
                sql_command += " >= "
            elif op == "eq":
                sql_command += " = "
            elif op == "contains":
                sql_command += " LIKE "
            sql_command += "? "
            parameters.append(value)
        sql_command += ") "
        # TODO: account for len(path) > 1
    if not include_outdated:
        sql_command += f"""
            AND (
                edit.entry_uuid IS NULL 
                OR tree.entry_hash = ( 
                    SELECT entry_hash FROM edit_log 
                    WHERE {auth_filter} entry_uuid = edit.entry_uuid
                      AND is_deletion = 0
                    ORDER BY timestamp DESC
                    LIMIT 1 
                )
            )
            """
    parameters.extend(auth_parameters)
    sql_command += "LIMIT ?"
    parameters.append(limit)
    logger.debug("Constructed filter SQL statement: " + sql_command)
    logger.debug("with parameters: " + str(parameters))

    cursor.execute(sql_command, parameters)
    return [row["entry_hash"] for row in cursor.fetchall()]


def read_entry_rows_by_filter(
    cursor: sqlite3.Cursor,
    filter: str,
    limit: int = 500,
    include_outdated: bool = False,
    include_deleted: bool = False,
    order_by_hash: bool = False,
    require_read_access: bool = False,
    user: str | None = None,
    api_key_ids: list[str] | None = None,
) -> list[sqlite3.Row]:
    """Returns a list of all (not deleted and not outdated) entry rows that match the filter. Filters are written as a comma separated list with the format: property.path__op=value,"""
    entry_hashes = read_entry_hashes_by_filter(
        cursor, filter, limit, include_outdated, require_read_access, user, api_key_ids
    )
    return read_entry_rows_by_hash(
        cursor,
        entry_hashes,
        limit,
        include_deleted,
        order_by_hash,
        require_read_access,
        user,
        api_key_ids,
    )


def _parse_entry_filter(filter: str) -> list[tuple[list[str], str, typing.Any]]:
    """Parses a filter string into a list of (path, op, value) tuples."""
    logger.debug("Parsing entry filter: " + filter)
    conditions = []
    if not filter or not filter.strip():
        return conditions
    if "," not in filter and "=" not in filter:
        return [("content", "contains", filter)]
    for condition_str in filter.split(","):
        if "=" in condition_str:
            key_part, value_part = condition_str.split("=", 1)
        else:
            key_part, value_part = condition_str, ""
        key_part = key_part.strip()
        value_part = value_part.strip()

        # extract op
        if "__" in key_part:
            path, op = key_part.rsplit("__", 1)
            if op not in {"lt", "lte", "gt", "gte", "eq", "contains", "exists"}:
                path, op = key_part, "eq"
        else:
            path, op = key_part, "eq"
        path = path.split(".")

        # extract value
        if value_part == "" and op == "eq":
            op, value = "exists", ""
        else:
            try:
                value = json.loads(value_part)
                if isinstance(value, (dict, list)):
                    value = value_part
            except (ValueError, SyntaxError):
                value = value_part  # fall back to raw string
        conditions.append((path, op, value))
    logger.debug("Filter conditions: " + str(conditions))
    return conditions


def _generate_auth_filter(
    require_read_access: bool, user: str | None = None, api_key_ids: list[str] | None = None
):
    auth_filter = ""
    auth_parameters = []
    if require_read_access:
        auth_filter_parts = []
        if user is not None:
            auth_filter_parts.append("read_access LIKE ?")
            auth_parameters.append(user)
        if api_key_ids is not None:
            for api_key in api_key_ids:
                auth_filter_parts.append("read_access LIKE ?")
                auth_parameters.append(api_key_ids)
        if len(auth_filter_parts) > 0:
            auth_filter = "(" + " OR ".join(auth_filter_parts) + ") AND"
        else:
            auth_filter = "read_access = '[]' AND"
    return auth_filter, auth_parameters


def write_entry(
    cursor: sqlite3.Cursor,
    entry: typing.Mapping | typing.Sequence | str | float | bool | bytes,
    edited_by: str,
    api_key_id: str | None = None,
) -> bytes:
    entry_tuple = convert_entry_to_tuple(cursor, entry, edited_by, api_key_id)
    entry_hash = entry_tuple[0]
    entry_uuid = entry_tuple[1]
    entry_timestamp = entry_tuple[2]
    read_access_str = entry_tuple[5]
    if (
        entry_uuid is not None
        and "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        # delete old versions of entry
        entry_version_hashes = read_entry_version_hashes(cursor, entry_uuid)
        if len(entry_version_hashes) > 0:
            cursor.execute(
                "DELETE FROM entries WHERE uuid = ? AND hash != ?",
                (entry_uuid, entry_hash),
            )
            cursor.execute(
                f"""
                DELETE FROM metadata_tree 
                WHERE entry_hash in ({",".join("?" for entry_version_hash in entry_version_hashes)}) 
                AND entry_hash != ?
                """,
                (*entry_version_hashes, entry_hash),
            )

    # write data to entry_file for large entries (>=10MB)
    if entry_tuple[3] is not None and len(entry_tuple[3]) >= 10 * 1024 * 1024:
        file_dir = file_dir_for_hash(entry_hash)
        file_path = os.path.join(file_dir, entry_hash.hex() + ".file")
        os.makedirs(file_dir, exist_ok=True)
        if not os.isfile(file_path):
            with open(file_path, "wb") as entry_file:
                entry_file.write(entry_tuple[3])
        entry_tuple[3] = None

    # write to entries
    cursor.execute(
        "INSERT OR REPLACE INTO entries VALUES(?, ?, ?, ?, ?, ?) ",
        entry_tuple,
    )

    # write to edit_log
    cursor.execute(
        """
        SELECT is_deletion, timestamp FROM edit_log 
        WHERE entry_hash = ? 
        ORDER BY timestamp DESC, is_deletion ASC
        LIMIT 1
        """,
        (entry_hash,),
    )
    edit_log_row = cursor.fetchone()
    if edit_log_row is None or edit_log_row["is_deletion"]:  # avoid duplicate edits
        validated_timestamp = entry_timestamp
        if (
            validated_timestamp is None
            or validated_timestamp + 1 > time.time()  # 1 second of leniency
            or (
                edit_log_row is not None
                and edit_log_row["timestamp"] > validated_timestamp
            )
        ):
            validated_timestamp = time.time()
        if (
            "quasilattice" in quasilattice.config
            and "archive_mode" in quasilattice.config["quasilattice"]
            and not quasilattice.config["quasilattice"]["archive_mode"]
        ):
            # delete outdated entries from edit_log
            if entry_uuid is not None:
                cursor.execute(
                    "DELETE FROM edit_log WHERE entry_uuid = ? AND timestamp < ?",
                    (entry_uuid, validated_timestamp),
                )
            else:
                cursor.execute(
                    "DELETE FROM edit_log WHERE entry_hash = ? AND timestamp < ?",
                    (entry_hash, validated_timestamp),
                )
        write_edit_log(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": entry_uuid,
                "is_deletion": False,
                "timestamp": validated_timestamp,
                "edited_by": edited_by,
                "api_key_id": api_key_id,
                "read_access": read_access_str,
            },
        )
        update_edit_log_read_accesses(cursor, entry_uuid, entry_hash, read_access_str)

    # write metadata
    if isinstance(entry, typing.Mapping):
        for key, value in entry.items():
            write_metadata_tree_rows_by_key_value(
                cursor, entry_hash, entry_timestamp, key, value
            )

    if entry_uuid is not None:
        return entry_uuid
    return entry_hash


def delete_entry_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    edited_by: str,
    api_key_id: str | None = None,
):
    entry_version_hashes = read_entry_version_hashes(cursor, entry_uuid)
    current_time = time.time()
    for entry_hash in entry_version_hashes:
        write_edit_log(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": entry_uuid,
                "is_deletion": True,
                "timestamp": current_time,
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    if (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        entry_version_hashes = read_entry_version_hashes(cursor, entry_uuid)
        if len(entry_version_hashes) > 0:
            cursor.execute(
                "DELETE FROM entries WHERE uuid = ?",
                (entry_uuid,),
            )
            cursor.execute(
                "DELETE FROM edit_log WHERE entry_uuid = ? AND timestamp < ?",
                (entry_uuid, current_time),
            )
            cursor.execute(
                "DELETE FROM aliases WHERE entry_uuid = ?",
                (entry_uuid,),
            )
            cursor.execute(
                "DELETE FROM read_access WHERE entry_uuid = ?",
                (entry_uuid,),
            )
            cursor.execute(
                "DELETE FROM write_access WHERE entry_uuid = ?",
                (entry_uuid,),
            )
            cursor.execute(
                f"""
                DELETE FROM metadata_tree 
                WHERE entry_hash in ({",".join("?" for entry_version_hash in entry_version_hashes)}) 
                """,
                entry_version_hashes,
            )


def undelete_entry_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    edited_by: str,
    api_key_id: str | None = None,
) -> bool:
    # TODO: add auth
    # TODO: account for new format
    cursor.execute(
        """
        SELECT * FROM edit_log 
        WHERE entry_uuid = ? AND is_deletion = 0 
        ORDER BY timestamp DESC, entry_hash DESC 
        LIMIT 1
        """,
        (entry_uuid,),
    )
    last_write_edit_log_row = cursor.fetchone()
    if last_write_edit_log_row is None:  # no version to restore
        return False
    cursor.execute(
        """
        SELECT * FROM edit_log 
        WHERE entry_uuid = ?
        ORDER BY timestamp DESC, is_deletion ASC, entry_hash DESC 
        LIMIT 1
        """,
        (entry_uuid,),
    )
    last_edit_log_row = cursor.fetchone()
    if last_edit_log_row["is_deletion"]:
        write_edit_log(
            cursor,
            {
                "entry_hash": last_write_edit_log_row["entry_hash"],
                "entry_uuid": last_write_edit_log_row["entry_uuid"],
                "is_deletion": False,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    return True


def delete_entry_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    edited_by: str,
    api_key_id: str | None = None,
):
    current_time = time.time()
    entry_row = read_entry_row_by_hash(cursor, entry_hash)
    if entry_row is not None:
        write_edit_log(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": entry_row["uuid"],
                "is_deletion": True,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    if (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        cursor.execute(
            "DELETE FROM entries WHERE hash = ?",
            (entry_hash,),
        )
        cursor.execute(
            "DELETE FROM edit_log WHERE entry_hash = ? AND timestamp < ?",
            (entry_hash, current_time),
        )
        cursor.execute(
            "DELETE FROM aliases WHERE entry_hash = ?",
            (entry_hash,),
        )
        cursor.execute(
            "DELETE FROM read_access WHERE entry_hash = ?",
            (entry_hash,),
        )
        cursor.execute(
            "DELETE FROM write_access WHERE entry_hash = ?",
            (entry_hash,),
        )
        cursor.execute(
            "DELETE FROM metadata_tree WHERE entry_hash = ?",
            (entry_hash,),
        )


def undelete_entry_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    edited_by: str,
    api_key_id: str | None = None,
) -> bool:
    cursor.execute(
        """
        SELECT * FROM edit_log 
        WHERE entry_hash = ? AND is_deletion = 0 
        ORDER BY timestamp DESC 
        LIMIT 1
        """,
        (entry_hash,),
    )
    last_write_edit_log_row = cursor.fetchone()
    if last_write_edit_log_row is None:  # no version to restore
        return False
    cursor.execute(
        """
        SELECT * FROM edit_log 
        WHERE entry_hash = ?
        ORDER BY timestamp DESC, is_deletion ASC
        LIMIT 1
        """,
        (entry_hash,),
    )
    last_edit_log_row = cursor.fetchone()
    if last_edit_log_row["is_deletion"]:
        write_edit_log(
            cursor,
            {
                "entry_hash": last_write_edit_log_row["entry_hash"],
                "entry_uuid": last_write_edit_log_row["entry_uuid"],
                "is_deletion": False,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    return True


def parse_entry_row(
    cursor: sqlite3.Cursor, entry_row: sqlite3.Row
) -> dict | list | str | float | int | bool | bytes | None:
    # extract data
    if entry_row["data"] is not None:
        raw_bytes = entry_row["data"]
    elif entry_row["data_zstd"] is not None:
        decompressor = zstandard.ZstdDecompressor()
        raw_bytes = decompressor.decompress(entry_row["data_zstd"])
    else:
        file_dir = file_dir_for_hash(entry_row["hash"])
        file_path = os.path.join(file_dir, entry_row["hash"].hex() + ".file")
        if os.path.isfile(file_path):
            with open(file_path, "rb") as file:
                raw_bytes = file.read()
        else:
            file_path = referenced_file(cursor, entry_row["hash"])
            if os.path.isfile(file_path):
                with open(file_path, "rb") as file:
                    raw_bytes = file.read()
            else:
                return None

    try:
        return json.loads(raw_bytes)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass

    try:
        return msgpack.unpackb(raw_bytes, raw=False)
    except (
        msgpack.exceptions.ExtraData,
        msgpack.exceptions.UnpackException,
        ValueError,
    ):
        pass

    return raw_bytes


def convert_entry_to_tuple(
    cursor: sqlite3.Cursor,
    entry: typing.Mapping | typing.Sequence | str | float | bool | bytes,
    edited_by: str = "",
    api_key_id: str | None = None,
) -> tuple:
    # convert to bytes
    if isinstance(entry, bytes):
        canonical_entry_bytes = entry
    else:
        try:
            canonical_entry_bytes = rfc8785.dumps(entry)
        except (TypeError, ValueError, RuntimeError, MemoryError, ArithmeticError):
            try:
                canonical_entry_bytes = msgpack.packb(entry)
            except (
                TypeError,
                ValueError,
                RuntimeError,
                MemoryError,
                ArithmeticError,
            ) as e:
                try:
                    canonical_entry_bytes = bytes(entry)
                except (TypeError, ValueError, OverflowError):
                    raise e

    try:
        entry = json.loads(canonical_entry_bytes)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass

    try:
        entry = msgpack.unpackb(canonical_entry_bytes, raw=False)
    except (
        msgpack.exceptions.ExtraData,
        msgpack.exceptions.UnpackException,
        ValueError,
    ):
        pass

    if isinstance(entry, typing.Mapping) and "uuid" in entry:
        if isinstance(entry["uuid"], uuid.UUID):
            entry_uuid = entry["uuid"].bytes
        elif isinstance(entry["uuid"], bytes):
            try:
                entry_uuid = uuid.UUID(bytes=entry["uuid"]).bytes
            except ValueError:
                entry_uuid = None  # invalid uuid bytes
        elif isinstance(entry["uuid"], str):
            try:
                entry_uuid = uuid.UUID(entry["uuid"]).bytes
            except ValueError:
                entry_uuid = None  # invalid uuid str
        else:
            entry_uuid = None

    if isinstance(entry, typing.Mapping) and "timestamp" in entry:
        if isinstance(entry["timestamp"], numbers.Real):
            try:
                timestamp = float(entry["timestamp"])
            except (ValueError, OverflowError):
                timestamp = None
        elif isinstance(entry["timestamp"], (datetime.datetime, datetime.date)):
            timestamp = entry["timestamp"].timestamp()
        else:
            timestamp = None

    if len(canonical_entry_bytes) < 10 * 1024 * 1024:  # entry size is less than 10MB:
        compressor = zstandard.ZstdCompressor()
        compressed_metadata_bytes = compressor.compress(canonical_entry_bytes)
        if len(compressed_metadata_bytes) < len(canonical_entry_bytes):
            data = None
            data_zstd = compressed_metadata_bytes
        else:
            data = canonical_entry_bytes
            data_zstd = None
    else:
        data = canonical_entry_bytes
        data_zstd = None

    # calculate entry_hash
    entry_hash = hashlib.sha256(canonical_entry_bytes).digest()

    # read access data
    if entry_uuid is not None:
        read_accesses = read_read_accesses_by_uuid(
            cursor, entry_uuid, edited_by, api_key_id
        )
    else:
        read_accesses = read_read_accesses_by_hash(
            cursor, entry_hash, edited_by, api_key_id
        )

    # construct tuple
    entry_tuple = (
        entry_hash,
        entry_uuid,
        timestamp,
        data,
        data_zstd,
        rfc8785.dumps(read_accesses).decode("utf-8"),
    )
    return entry_tuple


# endregion


# region edit_log
def read_edit_log_rows_after_time(
    cursor: sqlite3.Cursor, after_timestamp: float, limit: int = 500
) -> list[sqlite3.Row]:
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

def update_edit_log_read_accesses(cursor: sqlite3.Cursor, entry_uuid: bytes | None, entry_hash: bytes, read_access_str: str):
    if entry_uuid is not None:
        cursor.execute(
            "UPDATE edit_log SET read_access = ? WHERE entry_uuid = ?",
            (read_access_str,entry_uuid),
        )
    else:
        cursor.execute(
            "UPDATE edit_log SET read_access = ? WHERE entry_hash = ?",
            (read_access_str,entry_hash),
        )



def normalize_edit_log(edit_log: dict | sqlite3.Row | tuple) -> dict:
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
        read_access_str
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


# region aliases
def read_aliases_by_uuid(cursor: sqlite3.Cursor, entry_uuid: bytes) -> list[str]:
    return [row["alias"] for row in read_alias_rows_by_uuid(cursor, entry_uuid)]


def read_alias_rows_by_uuid(
    cursor: sqlite3.Cursor, entry_uuid: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current alias rows for an entry by uuid."""
    cursor.execute(
        """
        SELECT * FROM aliases AS aliases1
        WHERE aliases1.entry_uuid = ?
        AND aliases1.timestamp = (
            SELECT MAX(timestamp) FROM aliases WHERE alias = aliases1.alias
        )
        """,
        (entry_uuid,),
    )
    return cursor.fetchall()


def read_aliases_by_hash(cursor: sqlite3.Cursor, entry_hash: bytes) -> list[str]:
    return [row["alias"] for row in read_alias_rows_by_hash(cursor, entry_hash)]


def read_alias_rows_by_hash(
    cursor: sqlite3.Cursor, entry_hash: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current alias rows for an entry by hash."""
    cursor.execute(
        """
        SELECT * FROM aliases AS aliases1
        WHERE aliases1.entry_hash = ?
        AND aliases1.timestamp = (
            SELECT MAX(timestamp) FROM aliases WHERE alias = aliases1.alias
        )
        """,
        (entry_hash,),
    )
    return cursor.fetchall()


def read_alias_row(cursor: sqlite3.Cursor, alias: str) -> sqlite3.Row | None:
    """Returns the most recent alias_row, or None if it doesn't exist."""
    case_sensitive = quasilattice.config["quasilattice"]["case_sensitive_aliases"]
    if case_sensitive:
        cursor.execute(
            """
            SELECT * FROM aliases
            WHERE alias = ?
            ORDER BY timestamp DESC LIMIT 1
            """,
            (alias,),
        )
    else:
        cursor.execute(
            """
            SELECT * FROM aliases
            WHERE LOWER(alias) = ?
            ORDER BY timestamp DESC LIMIT 1
            """,
            (alias.lower(),),
        )
    return cursor.fetchone()


def resolve_entry_alias(
    cursor: sqlite3.Cursor, entry_alias: uuid.UUID | str | bytes
) -> bytes:
    if isinstance(entry_alias, uuid.UUID):
        return entry_alias.bytes
    if isinstance(entry_alias, bytes):
        return entry_alias
    alias_row = read_alias_row(cursor, entry_alias)
    if alias_row is not None and alias_row["entry_uuid"] is not None:
        return bytes(alias_row["entry_uuid"])
    elif alias_row is not None and alias_row["entry_hash"] is not None:
        return bytes(alias_row["entry_hash"])
    else:
        try:
            return bytes.fromhex(
                "".join(c for c in entry_alias if c in "0123456789abcdefABCDEF")
            )
        except (TypeError, ValueError):
            return b""
    return b""


def resolve_entry_aliases(
    cursor: sqlite3.Cursor,
    entry_ids: typing.Iterable[uuid.UUID | str | bytes],
    limit: int = 500,
) -> dict[str, bytes]:
    resolved_entry_ids = {}
    entry_aliases: list[str] = []
    for entry_id in entry_ids:
        if isinstance(entry_id, str):
            entry_aliases.append(
                entry_id
                if quasilattice.config["quasilattice"]["case_sensitive_aliases"]
                else entry_id.lower()
            )
        else:
            if isinstance(entry_id, uuid.UUID):
                resolved_entry_ids[str(entry_id)] = entry_id.bytes
            elif len(entry_id) == 16 or len(entry_id) == 32:
                resolved_entry_ids[entry_id.hex()] = entry_id
    if len(entry_aliases) > 0:
        alias_rows = quasilattice.database.read_alias_rows_by_alias(
            cursor, entry_aliases, limit
        )
    else:
        alias_rows = []

    found_aliases = []
    for alias_row in alias_rows:
        if alias_row["entry_uuid"] is not None:
            resolved_entry_ids[alias_row["alias"]] = alias_row["entry_uuid"]
        elif alias_row["entry_hash"] is not None:
            resolved_entry_ids[alias_row["alias"]] = alias_row["entry_hash"]
        found_aliases.append(
            alias_row["alias"]
            if quasilattice.config["quasilattice"]["case_sensitive_aliases"]
            else alias_row["alias"].lower()
        )

    for entry_alias in entry_aliases:  # process remaining aliases
        if entry_alias not in found_aliases:
            try:
                entry_alias_hex = "".join(
                    c for c in entry_alias if c in "0123456789abcdefABCDEF"
                )
                entry_alias_bytes = bytes.fromhex(entry_alias_hex)
                if len(entry_alias_bytes) == 16 or len(entry_alias_bytes) == 32:
                    resolved_entry_ids[entry_alias] = entry_alias_bytes
            except (TypeError, ValueError):
                pass
    return resolved_entry_ids


def read_alias_rows_by_alias(
    cursor: sqlite3.Cursor,
    aliases: list[str],
    limit: int = 500,
    order_by_hash: bool = False,
) -> list[sqlite3.Row]:
    """Returns a list of the most up to date rows of aliases."""
    case_sensitive = quasilattice.config["quasilattice"]["case_sensitive_aliases"]
    if case_sensitive:
        cursor.execute(
            f"""
            SELECT * FROM aliases AS aliases1
            WHERE aliases1.alias IN ({",".join("?" for alias in aliases)})
                AND aliases1.timestamp = (
                    SELECT MAX(timestamp) FROM aliases WHERE alias = aliases1.alias
                )
            ORDER BY {"hash DESC" if order_by_hash else "timestamp DESC"}
            LIMIT ?
            """,
            (*aliases, limit),
        )
    else:
        cursor.execute(
            f"""
            SELECT * FROM aliases AS aliases1
            WHERE LOWER(aliases1.alias) IN ({",".join("?" for alias in aliases)})
                AND aliases1.timestamp = (
                    SELECT MAX(timestamp) FROM aliases WHERE alias = aliases1.alias
                )
            ORDER BY {"hash DESC" if order_by_hash else "timestamp DESC"}
            LIMIT ?
            """,
            (*[alias.lower() for alias in aliases], limit),
        )
    return cursor.fetchall()


def read_alias_rows_after_time(
    cursor: sqlite3.Cursor, after_time: float, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of alias rows after after_time."""
    cursor.execute(
        """
            SELECT * FROM aliases
            WHERE timestamp > ?
            ORDER BY timestamp ASC LIMIT ?
            """,
        (after_time, limit),
    )
    return cursor.fetchall()


def read_aliases_before_time(
    cursor: sqlite3.Cursor, before_time: float, limit: int = 500
) -> list[str]:
    """Returns a list of current alises that were most recently edited before before_time"""
    case_sensitive = quasilattice.config["quasilattice"]["case_sensitive_aliases"]
    if case_sensitive:
        cursor.execute(
            """
            SELECT * FROM aliases AS aliases1
            WHERE aliases1.timestamp < ?
              AND (aliases1.entry_hash IS NOT NULL OR aliases1.entry_uuid IS NOT NULL)
              AND aliases1.timestamp = (
                SELECT MAX(timestamp) FROM aliases WHERE alias = aliases1.alias
              )
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (before_time, limit),
        )
    else:
        cursor.execute(
            """
            SELECT * FROM aliases AS aliases1
            WHERE aliases1.timestamp < ?
              AND (aliases1.entry_hash IS NOT NULL OR aliases1.entry_uuid IS NOT NULL)
              AND aliases1.timestamp = (
                SELECT MAX(timestamp) FROM aliases WHERE LOWER(alias) = LOWER(aliases1.alias)
              )
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (before_time, limit),
        )
    rows = cursor.fetchall()
    output = []
    for row in rows:
        if row["entry_uuid"] is not None or row["entry_hash"] is not None:
            output.append(row["alias"])
    return output


def read_alias_rows_before_time(
    cursor: sqlite3.Cursor, before_time: float, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of alias rows before before_time."""
    cursor.execute(
        """
            SELECT * FROM aliases
            WHERE timestamp < ?
            ORDER BY timestamp DESC LIMIT ?
            """,
        (before_time, limit),
    )
    return cursor.fetchall()


def read_alias_rows_after_hash(
    cursor: sqlite3.Cursor, after_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of alias rows after after_hash."""
    cursor.execute(
        """
            SELECT * FROM aliases
            WHERE hash > ?
            ORDER BY hash ASC LIMIT ?
            """,
        (after_hash, limit),
    )
    return cursor.fetchall()


def read_alias_rows_before_hash(
    cursor: sqlite3.Cursor, before_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of alias rows before before_hash."""
    cursor.execute(
        """
            SELECT * FROM aliases
            WHERE hash < ?
            ORDER BY hash DESC LIMIT ?
            """,
        (before_hash, limit),
    )
    return cursor.fetchall()


def write_alias_row(cursor: sqlite3.Cursor, alias_data: dict | sqlite3.Row | tuple):
    if isinstance(alias_data, dict):
        alias_data = convert_alias_to_tuple(alias_data)
    cursor.execute(
        "INSERT OR REPLACE INTO aliases VALUES(?, ?, ?, ?, ?, ?, ?) ", alias_data
    )


def set_aliases_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    aliases: list[str],
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_aliases = read_aliases_by_uuid(cursor, entry_uuid)
    for existing_alias in existing_aliases:
        if existing_alias not in aliases:  # should remove existing_alias
            if (
                "quasilattice" in quasilattice.config
                and "archive_mode" in quasilattice.config["quasilattice"]
                and not quasilattice.config["quasilattice"]["archive_mode"]
            ):
                # delete existing alias
                cursor.execute(
                    "DELETE FROM aliases WHERE alias = ? ", (existing_alias,)
                )
            # mark alias deleted
            write_alias_row(
                cursor,
                {
                    "entry_hash": None,
                    "entry_uuid": None,
                    "alias": existing_alias,
                    "timestamp": time.time(),
                    "edited_by": edited_by,
                    "api_key_id": api_key_id,
                },
            )
    for alias in aliases:
        if alias not in existing_aliases:
            write_alias_row(
                cursor,
                {
                    "entry_hash": None,
                    "entry_uuid": entry_uuid,
                    "alias": alias,
                    "timestamp": time.time(),
                    "edited_by": edited_by,
                    "api_key_id": api_key_id,
                },
            )
    _delete_outdated_aliases_if_not_in_archive_mode(cursor)


def add_alias_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    alias: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_aliases = read_aliases_by_uuid(cursor, entry_uuid)
    if alias not in existing_aliases:  # should add alias
        write_alias_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": entry_uuid,
                "alias": alias,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
        _delete_outdated_aliases_if_not_in_archive_mode(cursor)


def remove_alias_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    alias: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_aliases = read_aliases_by_uuid(cursor, entry_uuid)
    if alias in existing_aliases:  # should remove alias
        if (
            "quasilattice" in quasilattice.config
            and "archive_mode" in quasilattice.config["quasilattice"]
            and not quasilattice.config["quasilattice"]["archive_mode"]
        ):
            # delete existing alias
            cursor.execute("DELETE FROM aliases WHERE alias = ? ", (alias,))
        # mark alias deleted
        write_alias_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": None,
                "alias": alias,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )


def set_aliases_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    aliases: list[str],
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_aliases = read_aliases_by_hash(cursor, entry_hash)
    for existing_alias in existing_aliases:
        if existing_alias not in aliases:  # should remove existing_alias
            if (
                "quasilattice" in quasilattice.config
                and "archive_mode" in quasilattice.config["quasilattice"]
                and not quasilattice.config["quasilattice"]["archive_mode"]
            ):
                # delete existing alias
                cursor.execute(
                    "DELETE FROM aliases WHERE alias = ? ", (existing_alias,)
                )
            # mark alias deleted
            write_alias_row(
                cursor,
                {
                    "entry_hash": None,
                    "entry_uuid": None,
                    "alias": existing_alias,
                    "timestamp": time.time(),
                    "edited_by": edited_by,
                    "api_key_id": api_key_id,
                },
            )
    for alias in aliases:
        if alias not in existing_aliases:
            # add alias
            write_alias_row(
                cursor,
                {
                    "entry_hash": entry_hash,
                    "entry_uuid": None,
                    "alias": alias,
                    "timestamp": time.time(),
                    "edited_by": edited_by,
                    "api_key_id": api_key_id,
                },
            )
    _delete_outdated_aliases_if_not_in_archive_mode(cursor)


def add_alias_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    alias: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_aliases = read_aliases_by_hash(cursor, entry_hash)
    if alias not in existing_aliases:
        # add alias
        write_alias_row(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": None,
                "alias": alias,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
        _delete_outdated_aliases_if_not_in_archive_mode(cursor)


def remove_alias_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    alias: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_aliases = read_aliases_by_hash(cursor, entry_hash)
    if alias in existing_aliases:  # should remove alias
        if (
            "quasilattice" in quasilattice.config
            and "archive_mode" in quasilattice.config["quasilattice"]
            and not quasilattice.config["quasilattice"]["archive_mode"]
        ):
            # delete existing alias
            cursor.execute("DELETE FROM aliases WHERE alias = ? ", (alias,))
        # mark alias deleted
        write_alias_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": None,
                "alias": alias,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )


def remove_alias(
    cursor: sqlite3.Cursor,
    alias: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_aliases = read_alias_row(cursor, alias)
    if existing_aliases is not None:  # should remove alias
        if (
            "quasilattice" in quasilattice.config
            and "archive_mode" in quasilattice.config["quasilattice"]
            and not quasilattice.config["quasilattice"]["archive_mode"]
        ):
            # delete existing alias
            cursor.execute("DELETE FROM aliases WHERE alias = ? ", (alias,))
        # mark alias deleted
        write_alias_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": None,
                "alias": alias,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )


def write_default_alias_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    edited_by: str,
    api_key_id: str | None = None,
    ignore_existing_aliases: bool = False,
):
    if ignore_existing_aliases or len(read_aliases_by_uuid(cursor, entry_uuid)) == 0:
        add_alias_by_uuid(
            cursor,
            entry_uuid,
            _generate_unique_default_alias_str(cursor),
            edited_by,
            api_key_id,
        )


def write_default_alias_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    edited_by: str,
    api_key_id: str | None = None,
    ignore_existing_aliases: bool = False,
):
    if ignore_existing_aliases or len(read_aliases_by_hash(cursor, entry_hash)) == 0:
        add_alias_by_hash(
            cursor,
            entry_hash,
            _generate_unique_default_alias_str(cursor),
            edited_by,
            api_key_id,
        )


def _generate_unique_default_alias_str(cursor: sqlite3.Cursor) -> str:
    alias_generation_start = time.time()
    timeout_ms = quasilattice.config["quasilattice"]["default_alias_timeout_ms"]
    chars = quasilattice.config["quasilattice"]["default_alias_characters"]

    if len(chars) != len(set(chars)):
        logger.critical("Duplicate characters in default_alias_characters")
        raise ValueError("Duplicate characters in default_alias_characters")

    if len(chars) < 2:
        logger.critical("Too few characters in default_alias_characters")
        raise ValueError("Too few characters in default_alias_characters")

    # blindly try to find a unique alias with the current_default_alias_length
    while time.time() - alias_generation_start < timeout_ms / 1000.0:
        default_alias = "".join(
            random.choices(chars, k=quasilattice.current_default_alias_length)
        )
        if read_alias_row(cursor, default_alias) is None:  # found a unique alias!!
            return default_alias

    logger.debug("Default alias generation timed out")

    # recalculate current_default_alias_length
    cursor.execute("SELECT COUNT(DISTINCT alias) FROM aliases")
    count = max(cursor.fetchone()[0], 10)
    quasilattice.current_default_alias_length = max(
        math.ceil(math.log(count * 100 / 99, len(chars))),
        quasilattice.current_default_alias_length,
    )
    update_info(cursor)

    logger.debug(
        "Current default alias length = "
        + str(int(quasilattice.current_default_alias_length))
    )

    # find a unique alias (guaranteed to succeed eventually)
    while True:  # 99.996% chance this completes in less than 1000 iterations
        default_alias = "".join(
            random.choices(chars, k=quasilattice.current_default_alias_length)
        )
        if read_alias_row(cursor, default_alias) is None:
            return default_alias


def normalize_alias(alias_data: dict | sqlite3.Row | tuple) -> dict:
    if isinstance(alias_data, tuple):
        return convert_alias_to_dict(alias_data)

    if alias_data["entry_hash"] is None:
        entry_hash_str = None
    elif isinstance(alias_data["entry_hash"], str):
        entry_hash_str = bytes.fromhex(alias_data["entry_hash"]).hex()
    else:
        entry_hash_str = bytes(alias_data["entry_hash"]).hex()

    if alias_data["entry_uuid"] is None:
        entry_uuid_str = None
    elif isinstance(alias_data["entry_uuid"], uuid.UUID):
        entry_uuid_str = str(alias_data["entry_uuid"])
    elif isinstance(alias_data["entry_uuid"], bytes):
        entry_uuid_str = str(uuid.UUID(bytes=alias_data["entry_uuid"]))
    else:
        entry_uuid_str = str(uuid.UUID(alias_data["entry_uuid"]))

    return {
        "entry_hash": entry_hash_str,
        "entry_uuid": entry_uuid_str,
        "alias": str(alias_data["alias"]),
        "timestamp": float(alias_data["timestamp"]),
        "edited_by": str(alias_data["edited_by"]),
        "api_key_id": str(alias_data["api_key_id"])
        if alias_data["api_key_id"] is not None
        else None,
    }


def calculate_alias_hash(alias_data: dict | sqlite3.Row | tuple) -> bytes:
    hashable_dict = normalize_alias(alias_data)
    hashable_bytes = rfc8785.dumps(hashable_dict)
    return hashlib.sha256(hashable_bytes).digest()


def convert_alias_to_tuple(alias_data: dict | sqlite3.Row):
    alias_dict = normalize_alias(alias_data)
    return (
        bytes.fromhex(alias_dict["entry_hash"])
        if alias_dict["entry_hash"] is not None
        else None,
        uuid.UUID(alias_dict["entry_uuid"]).bytes
        if alias_dict["entry_uuid"] is not None
        else None,
        alias_dict["alias"],
        alias_dict["timestamp"],
        alias_dict["edited_by"],
        alias_dict["api_key_id"],
        calculate_alias_hash(alias_dict),
    )


def convert_alias_to_dict(alias_tuple: sqlite3.Row | tuple) -> dict:
    alias_dict = {
        "entry_hash": alias_tuple[0],
        "entry_uuid": alias_tuple[1],
        "alias": alias_tuple[2],
        "timestamp": alias_tuple[3],
        "edited_by": alias_tuple[4],
        "api_key_id": alias_tuple[5],
    }
    return normalize_alias(alias_dict)


def _delete_outdated_aliases_if_not_in_archive_mode(cursor: sqlite3.Cursor):
    if (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        # delete outdated alias rows
        cursor.execute(
            """
            DELETE FROM aliases AS aliases1
            WHERE aliases1.timestamp < (
                SELECT MAX(timestamp) FROM aliases WHERE alias = aliases1.alias
            )
            """
        )


# endregion


# region read_access
def read_read_accesses_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    default_edited_by: str = "",
    default_api_key_id: str | None = None,
) -> list[str]:
    read_access_rows = read_read_access_rows_by_uuid(cursor, entry_uuid)
    if len(read_access_rows) == 0:
        # default access
        cursor.execute(
            """
            SELECT edited_by, api_key_id FROM edit_log 
            WHERE entry_uuid = ?
            ORDER BY timestamp ASC, is_deletion ASC, entry_hash ASC 
            LIMIT 1
            """,
            (entry_uuid,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is None:
            if default_api_key_id is None:
                return [default_edited_by]
            return [default_edited_by, default_api_key_id]
        else:
            if edit_log_data["api_key_id"] is not None:
                return [edit_log_data["edited_by"], edit_log_data["api_key_id"]]
            return [edit_log_data["edited_by"]]
    elif len(read_access_rows) == 1 and read_access_rows[0]["read_access"] is None:
        return []  # public entry
    return [row["read_access"] for row in read_access_rows]


def read_read_access_rows_by_uuid(
    cursor: sqlite3.Cursor, entry_uuid: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current read_access rows for an entry by uuid."""
    cursor.execute(
        """
        SELECT * FROM read_access
        WHERE entry_uuid = ?
          AND timestamp = (
              SELECT MAX(timestamp) FROM read_access WHERE entry_uuid = ?
          )
        """,
        (entry_uuid, entry_uuid),
    )
    return cursor.fetchall()


def read_read_access_rows_by_uuids(
    cursor: sqlite3.Cursor, entry_uuids: list[bytes], limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of current read_access rows for multiple entries by uuids."""
    cursor.execute(
        f"""
            SELECT * FROM read_access AS read_access1
            WHERE read_access1.entry_uuid IN ({",".join("?" for entry_uuid in entry_uuids)})
              AND read_access1.timestamp = (
                SELECT MAX(timestamp) FROM read_access WHERE entry_uuid = read_access1.entry_uuid
              )
            ORDER BY entry_uuid ASC, timestamp DESC
            LIMIT ?
            """,
        (*entry_uuids, limit),
    )
    return cursor.fetchall()


def read_read_accesses_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    default_edited_by: str = "",
    default_api_key_id: str | None = None,
) -> list[str]:
    read_access_rows = read_read_access_rows_by_hash(cursor, entry_hash)
    if len(read_access_rows) == 0:
        # default access
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is None:
            return []
        else:
            if edit_log_data["entry_uuid"] is not None:
                return read_read_access_rows_by_uuid(
                    cursor, edit_log_data["entry_uuid"]
                )
            if edit_log_data["api_key_id"] is not None:
                return [edit_log_data["edited_by"], edit_log_data["api_key_id"]]
            return [edit_log_data["edited_by"]]
    elif len(read_access_rows) == 1 and read_access_rows[0]["read_access"] is None:
        return []  # public entry
    return [row["read_access"] for row in read_access_rows]


def read_read_access_rows_by_hash(
    cursor: sqlite3.Cursor, entry_hash: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current read_access rows for an entry by hash."""
    cursor.execute(
        """
        SELECT * FROM read_access
        WHERE entry_hash = ?
          AND timestamp = (
              SELECT MAX(timestamp) FROM read_access WHERE entry_hash = ?
          )
        """,
        (entry_hash, entry_hash),
    )
    return cursor.fetchall()


def read_read_access_rows_by_hashes(
    cursor: sqlite3.Cursor, entry_hashes: list[bytes], limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of current read_access rows for multiple entries by uuids."""
    cursor.execute(
        f"""
            SELECT * FROM read_access AS read_access1
            WHERE read_access1.entry_hash IN ({",".join("?" for entry_hash in entry_hashes)})
              AND read_access1.timestamp = (
                SELECT MAX(timestamp) FROM read_access WHERE entry_hash = read_access1.entry_hash
              )
            ORDER BY entry_uuid ASC, timestamp DESC
            LIMIT ?
            """,
        (*entry_hashes, limit),
    )
    return cursor.fetchall()


def read_read_accesses_by_ids(
    cursor: sqlite3.Cursor,
    entry_ids: typing.Iterable[uuid.UUID | str | bytes],
    limit: int = 500,
    default_edited_by: str = "",
    default_api_key_id: str | None = None,
) -> dict[str, list]:
    entry_ids = resolve_entry_aliases(cursor, entry_ids, limit)
    entry_uuids = [id for id in set(entry_ids.values()) if len(id) == 16]
    entry_hashes = [id for id in set(entry_ids.values()) if len(id) == 32]
    read_accesses = {}
    read_access_uuid_rows = read_read_access_rows_by_uuids(cursor, entry_uuids, limit)
    read_access_hash_rows = read_read_access_rows_by_hashes(cursor, entry_hashes, limit)
    missing_entry_uuids = set()
    missing_entry_hashes = set()

    for entry_uuid in entry_uuids:
        rows = [row for row in read_access_uuid_rows if row["entry_uuid"] == entry_uuid]
        if not rows:
            missing_entry_uuids.add(entry_uuid)
        elif len(rows) == 1 and rows[0]["read_access"] is None:
            read_accesses[entry_uuid] = []
        else:
            read_accesses[entry_uuid] = [row["read_access"] for row in rows]

    if len(missing_entry_uuids) > 0:
        # default access
        cursor.execute(
            f"""
            SELECT * FROM edit_log AS edit_log1
            WHERE edit_log1.entry_uuid IN ({",".join("?" for entry_uuid in missing_entry_uuids)})
              AND edit_log1.timestamp = (
                SELECT MAX(timestamp) FROM edit_log WHERE entry_uuid = edit_log1.entry_uuid
              )
            ORDER BY entry_uuid ASC, timestamp ASC, is_deletion ASC 
            LIMIT ?
            """,
            (*entry_hashes, limit),
        )
        edit_log_rows = cursor.fetchall()
        for edit_log_row in edit_log_rows:
            if edit_log_row["api_key_idu"] is not None:
                read_accesses[edit_log_row["entry_uuid"]] = [
                    edit_log_row["edited_by"],
                    edit_log_row["api_key_id"],
                ]
            else:
                read_accesses[edit_log_row["entry_uuid"]] = [edit_log_row["edited_by"]]
        for missing_entry_uuid in missing_entry_uuids:
            # TODO: check for truncated hashes
            if missing_entry_uuid not in read_accesses:
                if default_api_key_id is None:
                    read_accesses[missing_entry_uuid] = [default_edited_by]
                else:
                    read_accesses[missing_entry_uuid] = [
                        default_edited_by,
                        default_api_key_id,
                    ]
    # TODO: process hashes

    return read_accesses


def read_read_access_rows_after_time(
    cursor: sqlite3.Cursor, after_time: float, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of read_access rows after after_time."""
    cursor.execute(
        """
            SELECT * FROM read_access
            WHERE timestamp > ?
            ORDER BY timestamp ASC LIMIT ?
            """,
        (after_time, limit),
    )
    return cursor.fetchall()


def read_read_access_rows_before_time(
    cursor: sqlite3.Cursor, before_time: float, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of read_access rows before before_time."""
    cursor.execute(
        """
            SELECT * FROM read_access
            WHERE timestamp < ?
            ORDER BY timestamp DESC LIMIT ?
            """,
        (before_time, limit),
    )
    return cursor.fetchall()


def read_read_access_rows_after_hash(
    cursor: sqlite3.Cursor, after_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of read_access rows after after_hash."""
    cursor.execute(
        """
            SELECT * FROM read_access
            WHERE hash > ?
            ORDER BY hash ASC LIMIT ?
            """,
        (after_hash, limit),
    )
    return cursor.fetchall()


def read_read_access_rows_before_hash(
    cursor: sqlite3.Cursor, before_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of read_access rows before before_hash."""
    cursor.execute(
        """
            SELECT * FROM read_access
            WHERE hash < ?
            ORDER BY hash DESC LIMIT ?
            """,
        (before_hash, limit),
    )
    return cursor.fetchall()


def _write_read_access_row(
    cursor: sqlite3.Cursor, read_access_data: dict | sqlite3.Row | tuple
):
    if isinstance(read_access_data, dict):
        read_access_data = convert_read_access_to_tuple(read_access_data)
    cursor.execute(
        "INSERT OR REPLACE INTO read_access VALUES(?, ?, ?, ?, ?, ?, ?) ",
        read_access_data,
    )


def set_read_accesses_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    read_accesses: list[str],
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_read_access_rows = read_read_access_rows_by_uuid(cursor, entry_uuid)
    existing_read_accesses = [row["read_access"] for row in existing_read_access_rows]
    current_time = time.time()
    if len(read_accesses) == 0:
        _write_read_access_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": entry_uuid,
                "read_access": None,
                "timestamp": current_time,
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    for read_access in read_accesses:
        _write_read_access_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": entry_uuid,
                "read_access": read_access,
                "timestamp": current_time,
                "edited_by": edited_by
                if read_access not in existing_read_accesses
                else existing_read_access_rows[
                    existing_read_accesses.index(read_access)
                ]["edited_by"],
                "api_key_id": api_key_id
                if read_access not in existing_read_accesses
                else existing_read_access_rows[
                    existing_read_accesses.index(read_access)
                ]["api_key_id"],
            },
        )
    _delete_outdated_read_access_if_not_in_archive_mode(cursor)


def add_read_access_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    read_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    read_accesses = read_read_accesses_by_uuid(cursor, entry_uuid)
    if read_access not in read_accesses:
        read_accesses.append(read_access)
        set_read_accesses_by_uuid(
            cursor, entry_uuid, read_accesses, edited_by, api_key_id
        )


def remove_read_access_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    read_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    read_accesses = read_read_accesses_by_uuid(cursor, entry_uuid)
    if read_access in read_accesses:
        read_accesses.remove(read_access)
        set_read_accesses_by_uuid(
            cursor, entry_uuid, read_accesses, edited_by, api_key_id
        )


def set_read_accesses_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    read_accesses: list[str],
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_read_access_rows = read_read_access_rows_by_hash(cursor, entry_hash)
    existing_read_accesses = [row["read_access"] for row in existing_read_access_rows]
    if len(existing_read_access_rows) == 0:
        # check if this hash references a uuid
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is None:
            logger.critical(f"Entry with sha256 hash {entry_hash.hex()} does not exist")
            raise LookupError(
                f"Entry with sha256 hash {entry_hash.hex()} does not exist"
            )
        if edit_log_data["entry_uuid"] is not None:
            return set_read_accesses_by_uuid(
                cursor,
                edit_log_data["entry_uuid"],
                read_accesses,
                edited_by,
                api_key_id,
            )
    current_time = time.time()
    if len(read_accesses) == 0:
        _write_read_access_row(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": None,
                "read_access": None,
                "timestamp": current_time,
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    for read_access in read_accesses:
        _write_read_access_row(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": None,
                "read_access": read_access,
                "timestamp": current_time,
                "edited_by": edited_by
                if read_access not in existing_read_accesses
                else existing_read_access_rows[
                    existing_read_accesses.index(read_access)
                ]["edited_by"],
                "api_key_id": api_key_id
                if read_access not in existing_read_accesses
                else existing_read_access_rows[
                    existing_read_accesses.index(read_access)
                ]["api_key_id"],
            },
        )
    _delete_outdated_read_access_if_not_in_archive_mode(cursor)


def add_read_access_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    read_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    read_access_rows = read_read_access_rows_by_hash(cursor, entry_hash)
    read_accesses = [row["read_access"] for row in read_access_rows]
    if len(read_access_rows) == 0:
        # account for default access
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is not None:
            if edit_log_data["entry_uuid"] is not None:
                return add_read_access_by_uuid(
                    cursor,
                    edit_log_data["entry_uuid"],
                    read_access,
                    edited_by,
                    api_key_id,
                )
            read_accesses.append(edit_log_data["edited_by"])
            if edit_log_data["api_key_id"] is not None:
                read_accesses.append(edit_log_data["api_key_id"])
    if read_access not in read_accesses:
        read_accesses.append(read_access)
        set_read_accesses_by_hash(
            cursor, entry_hash, read_accesses, edited_by, api_key_id
        )


def remove_read_access_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    read_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    read_access_rows = read_read_access_rows_by_hash(cursor, entry_hash)
    read_accesses = [row["read_access"] for row in read_access_rows]
    if len(read_access_rows) == 0:
        # account for default access
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is not None:
            if edit_log_data["entry_uuid"] is not None:
                return remove_read_access_by_uuid(
                    cursor,
                    edit_log_data["entry_uuid"],
                    read_access,
                    edited_by,
                    api_key_id,
                )
            read_accesses.append(edit_log_data["edited_by"])
            if edit_log_data["api_key_id"] is not None:
                read_accesses.append(edit_log_data["api_key_id"])
    if read_access in read_accesses:
        read_accesses.remove(read_access)
        set_read_accesses_by_hash(
            cursor, entry_hash, read_accesses, edited_by, api_key_id
        )


def normalize_read_access(read_access_data: dict | sqlite3.Row | tuple) -> dict:
    if isinstance(read_access_data, tuple):
        return convert_read_access_to_dict(read_access_data)

    if read_access_data["entry_hash"] is None:
        entry_hash_str = None
    elif isinstance(read_access_data["entry_hash"], str):
        entry_hash_str = bytes.fromhex(read_access_data["entry_hash"]).hex()
    else:
        entry_hash_str = bytes(read_access_data["entry_hash"]).hex()

    if read_access_data["entry_uuid"] is None:
        entry_uuid_str = None
    elif isinstance(read_access_data["entry_uuid"], uuid.UUID):
        entry_uuid_str = str(read_access_data["entry_uuid"])
    elif isinstance(read_access_data["entry_uuid"], bytes):
        entry_uuid_str = str(uuid.UUID(bytes=read_access_data["entry_uuid"]))
    else:
        entry_uuid_str = str(uuid.UUID(read_access_data["entry_uuid"]))

    return {
        "entry_hash": entry_hash_str,
        "entry_uuid": entry_uuid_str,
        "read_access": str(read_access_data["read_access"])
        if read_access_data["read_access"] is not None
        else None,
        "timestamp": float(read_access_data["timestamp"]),
        "edited_by": str(read_access_data["edited_by"]),
        "api_key_id": str(read_access_data["api_key_id"])
        if read_access_data["api_key_id"] is not None
        else None,
    }


def calculate_read_access_hash(read_access_data: dict | sqlite3.Row | tuple) -> bytes:
    hashable_dict = normalize_read_access(read_access_data)
    hashable_bytes = rfc8785.dumps(hashable_dict)
    return hashlib.sha256(hashable_bytes).digest()


def convert_read_access_to_tuple(read_access_data: dict | sqlite3.Row):
    read_access_dict = normalize_read_access(read_access_data)
    return (
        bytes.fromhex(read_access_dict["entry_hash"])
        if read_access_dict["entry_hash"] is not None
        else None,
        uuid.UUID(read_access_dict["entry_uuid"]).bytes
        if read_access_dict["entry_uuid"] is not None
        else None,
        read_access_dict["read_access"],
        read_access_dict["timestamp"],
        read_access_dict["edited_by"],
        read_access_dict["api_key_id"],
        calculate_read_access_hash(read_access_dict),
    )


def convert_read_access_to_dict(read_access_tuple: sqlite3.Row | tuple) -> dict:
    read_access_dict = {
        "entry_hash": read_access_tuple[0],
        "entry_uuid": read_access_tuple[1],
        "read_access": read_access_tuple[2],
        "timestamp": read_access_tuple[3],
        "edited_by": read_access_tuple[4],
        "api_key_id": read_access_tuple[5],
    }
    return normalize_read_access(read_access_dict)


def _delete_outdated_read_access_if_not_in_archive_mode(cursor: sqlite3.Cursor):
    if (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        # delete outdated read_access rows
        cursor.execute(
            """
            DELETE FROM read_access AS read_access1
            WHERE read_access1.timestamp < (
                SELECT MAX(timestamp) FROM read_access
                WHERE 
                (read_access1.entry_uuid IS NOT NULL
                    AND entry_hash IS NULL
                    AND entry_uuid = read_access1.entry_uuid)
                OR
                (read_access1.entry_hash IS NOT NULL
                    AND entry_uuid IS NULL
                    AND entry_hash = read_access1.entry_hash)
                )
            )
            """
        )


# endregion


# region write_access
def read_write_accesses_by_uuid(cursor: sqlite3.Cursor, entry_uuid: bytes) -> list[str]:
    write_access_rows = read_write_access_rows_by_uuid(cursor, entry_uuid)
    if len(write_access_rows) == 0:
        # default access
        cursor.execute(
            """
            SELECT edited_by, api_key_id FROM edit_log 
            WHERE entry_uuid = ?
            ORDER BY timestamp ASC, is_deletion ASC, entry_hash ASC 
            LIMIT 1
            """,
            (entry_uuid,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is None:
            return []
        else:
            if edit_log_data["api_key_id"] is not None:
                return [edit_log_data["edited_by"], edit_log_data["api_key_id"]]
            return [edit_log_data["edited_by"]]
    elif len(write_access_rows) == 1 and write_access_rows[0]["write_access"] is None:
        return []  # public entry
    return [row["write_access"] for row in write_access_rows]


def read_write_access_rows_by_uuid(
    cursor: sqlite3.Cursor, entry_uuid: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current write_access rows for an entry by uuid."""
    cursor.execute(
        """
        SELECT * FROM write_access
        WHERE entry_uuid = ?
          AND timestamp = (
              SELECT MAX(timestamp) FROM write_access WHERE entry_uuid = ?
          )
        """,
        (entry_uuid, entry_uuid),
    )
    return cursor.fetchall()


def read_write_access_rows_by_uuids(
    cursor: sqlite3.Cursor, entry_uuids: list[bytes], limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of current write_access rows for multiple entries by uuids."""
    cursor.execute(
        f"""
            SELECT * FROM write_access AS write_access1
            WHERE write_access1.entry_uuid IN ({",".join("?" for entry_uuid in entry_uuids)})
              AND write_access1.timestamp = (
                SELECT MAX(timestamp) FROM write_access WHERE entry_uuid = write_access1.entry_uuid
              )
            ORDER BY entry_uuid ASC, timestamp DESC
            LIMIT ?
            """,
        (*entry_uuids, limit),
    )
    return cursor.fetchall()


def read_write_accesses_by_hash(cursor: sqlite3.Cursor, entry_hash: bytes) -> list[str]:
    write_access_rows = read_write_access_rows_by_hash(cursor, entry_hash)
    if len(write_access_rows) == 0:
        # default access
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is None:
            return []
        else:
            if edit_log_data["entry_uuid"] is not None:
                return read_write_access_rows_by_uuid(
                    cursor, edit_log_data["entry_uuid"]
                )
            if edit_log_data["api_key_id"] is not None:
                return [edit_log_data["edited_by"], edit_log_data["api_key_id"]]
            return [edit_log_data["edited_by"]]
    elif len(write_access_rows) == 1 and write_access_rows[0]["write_access"] is None:
        return []  # public entry
    return [row["write_access"] for row in write_access_rows]


def read_write_access_rows_by_hash(
    cursor: sqlite3.Cursor, entry_hash: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current write_access rows for an entry by hash."""
    cursor.execute(
        """
        SELECT * FROM write_access
        WHERE entry_hash = ?
          AND timestamp = (
              SELECT MAX(timestamp) FROM write_access WHERE entry_hash = ?
          )
        """,
        (entry_hash, entry_hash),
    )
    return cursor.fetchall()


def read_write_access_rows_by_hashes(
    cursor: sqlite3.Cursor, entry_hashes: list[bytes], limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of current write_access rows for multiple entries by uuids."""
    cursor.execute(
        f"""
            SELECT * FROM write_access AS write_access1
            WHERE write_access1.entry_hash IN ({",".join("?" for entry_hash in entry_hashes)})
              AND write_access1.timestamp = (
                SELECT MAX(timestamp) FROM write_access WHERE entry_hash = write_access1.entry_hash
              )
            ORDER BY entry_uuid ASC, timestamp DESC
            LIMIT ?
            """,
        (*entry_hashes, limit),
    )
    return cursor.fetchall()


def read_write_accesses_by_ids(
    cursor: sqlite3.Cursor,
    entry_ids: typing.Iterable[uuid.UUID | str | bytes],
    limit: int = 500,
) -> dict[str, list]:
    entry_ids = resolve_entry_aliases(cursor, entry_ids, limit)
    entry_uuids = [id for id in set(entry_ids.values()) if len(id) == 16]
    entry_hashes = [id for id in set(entry_ids.values()) if len(id) == 32]
    write_accesses = {}
    write_access_uuid_rows = read_write_access_rows_by_uuids(cursor, entry_uuids, limit)
    write_access_hash_rows = read_write_access_rows_by_hashes(
        cursor, entry_hashes, limit
    )
    # TODO: Process rows and apply logic for default access and public access
            # TODO: check for truncated hashes
    return write_accesses


def read_write_access_rows_after_time(
    cursor: sqlite3.Cursor, after_time: float, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of write_access rows after after_time."""
    cursor.execute(
        """
            SELECT * FROM write_access
            WHERE timestamp > ?
            ORDER BY timestamp ASC LIMIT ?
            """,
        (after_time, limit),
    )
    return cursor.fetchall()


def read_write_access_rows_before_time(
    cursor: sqlite3.Cursor, before_time: float, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of write_access rows before before_time."""
    cursor.execute(
        """
            SELECT * FROM write_access
            WHERE timestamp < ?
            ORDER BY timestamp DESC LIMIT ?
            """,
        (before_time, limit),
    )
    return cursor.fetchall()


def read_write_access_rows_after_hash(
    cursor: sqlite3.Cursor, after_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of write_access rows after after_hash."""
    cursor.execute(
        """
            SELECT * FROM write_access
            WHERE hash > ?
            ORDER BY hash ASC LIMIT ?
            """,
        (after_hash, limit),
    )
    return cursor.fetchall()


def read_write_access_rows_before_hash(
    cursor: sqlite3.Cursor, before_hash: bytes, limit: int = 500
) -> list[sqlite3.Row]:
    """Returns a list of write_access rows before before_hash."""
    cursor.execute(
        """
            SELECT * FROM write_access
            WHERE hash < ?
            ORDER BY hash DESC LIMIT ?
            """,
        (before_hash, limit),
    )
    return cursor.fetchall()


def _write_write_access_row(
    cursor: sqlite3.Cursor, write_access_data: dict | sqlite3.Row | tuple
):
    if isinstance(write_access_data, dict):
        write_access_data = convert_write_access_to_tuple(write_access_data)
    cursor.execute(
        "INSERT OR REPLACE INTO write_access VALUES(?, ?, ?, ?, ?, ?, ?) ",
        write_access_data,
    )


def set_write_accesses_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    write_accesses: list[str],
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_write_access_rows = read_write_access_rows_by_uuid(cursor, entry_uuid)
    existing_write_accesses = [
        row["write_access"] for row in existing_write_access_rows
    ]
    current_time = time.time()
    if len(write_accesses) == 0:
        _write_write_access_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": entry_uuid,
                "write_access": None,
                "timestamp": current_time,
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    for write_access in write_accesses:
        _write_write_access_row(
            cursor,
            {
                "entry_hash": None,
                "entry_uuid": entry_uuid,
                "write_access": write_access,
                "timestamp": current_time,
                "edited_by": edited_by
                if write_access not in existing_write_accesses
                else existing_write_access_rows[
                    existing_write_accesses.index(write_access)
                ]["edited_by"],
                "api_key_id": api_key_id
                if write_access not in existing_write_accesses
                else existing_write_access_rows[
                    existing_write_accesses.index(write_access)
                ]["api_key_id"],
            },
        )
    _delete_outdated_write_access_if_not_in_archive_mode(cursor)


def add_write_access_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    write_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    write_accesses = read_write_accesses_by_uuid(cursor, entry_uuid)
    if write_access not in write_accesses:
        write_accesses.append(write_access)
        set_write_accesses_by_uuid(
            cursor, entry_uuid, write_accesses, edited_by, api_key_id
        )


def remove_write_access_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    write_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    write_accesses = read_write_accesses_by_uuid(cursor, entry_uuid)
    if write_access in write_accesses:
        write_accesses.remove(write_access)
        set_write_accesses_by_uuid(
            cursor, entry_uuid, write_accesses, edited_by, api_key_id
        )


def set_write_accesses_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    write_accesses: list[str],
    edited_by: str,
    api_key_id: str | None = None,
):
    existing_write_access_rows = read_write_access_rows_by_hash(cursor, entry_hash)
    existing_write_accesses = [
        row["write_access"] for row in existing_write_access_rows
    ]
    if len(existing_write_access_rows) == 0:
        # check if this hash references a uuid
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is None:
            logger.critical(f"Entry with sha256 hash {entry_hash.hex()} does not exist")
            raise LookupError(
                f"Entry with sha256 hash {entry_hash.hex()} does not exist"
            )
        if edit_log_data["entry_uuid"] is not None:
            return set_write_accesses_by_uuid(
                cursor,
                edit_log_data["entry_uuid"],
                write_accesses,
                edited_by,
                api_key_id,
            )
    current_time = time.time()
    if len(write_accesses) == 0:
        _write_write_access_row(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": None,
                "write_access": None,
                "timestamp": current_time,
                "edited_by": edited_by,
                "api_key_id": api_key_id,
            },
        )
    for write_access in write_accesses:
        _write_write_access_row(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": None,
                "write_access": write_access,
                "timestamp": current_time,
                "edited_by": edited_by
                if write_access not in existing_write_accesses
                else existing_write_access_rows[
                    existing_write_accesses.index(write_access)
                ]["edited_by"],
                "api_key_id": api_key_id
                if write_access not in existing_write_accesses
                else existing_write_access_rows[
                    existing_write_accesses.index(write_access)
                ]["api_key_id"],
            },
        )
    _delete_outdated_write_access_if_not_in_archive_mode(cursor)


def add_write_access_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    write_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    write_access_rows = read_write_access_rows_by_hash(cursor, entry_hash)
    write_accesses = [row["write_access"] for row in write_access_rows]
    if len(write_access_rows) == 0:
        # account for default access
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is not None:
            if edit_log_data["entry_uuid"] is not None:
                return add_write_access_by_uuid(
                    cursor,
                    edit_log_data["entry_uuid"],
                    write_access,
                    edited_by,
                    api_key_id,
                )
            write_accesses.append(edit_log_data["edited_by"])
            if edit_log_data["api_key_id"] is not None:
                write_accesses.append(edit_log_data["api_key_id"])
    if write_access not in write_accesses:
        write_accesses.append(write_access)
        set_write_accesses_by_hash(
            cursor, entry_hash, write_accesses, edited_by, api_key_id
        )


def remove_write_access_by_hash(
    cursor: sqlite3.Cursor,
    entry_hash: bytes,
    write_access: str,
    edited_by: str,
    api_key_id: str | None = None,
):
    write_access_rows = read_write_access_rows_by_hash(cursor, entry_hash)
    write_accesses = [row["write_access"] for row in write_access_rows]
    if len(write_access_rows) == 0:
        # account for default access
        cursor.execute(
            """
            SELECT entry_uuid, edited_by, api_key_id FROM edit_log 
            WHERE entry_hash = ?
            ORDER BY timestamp ASC, is_deletion ASC 
            LIMIT 1
            """,
            (entry_hash,),
        )
        edit_log_data = cursor.fetchone()
        if edit_log_data is not None:
            if edit_log_data["entry_uuid"] is not None:
                return remove_write_access_by_uuid(
                    cursor,
                    edit_log_data["entry_uuid"],
                    write_access,
                    edited_by,
                    api_key_id,
                )
            write_accesses.append(edit_log_data["edited_by"])
            if edit_log_data["api_key_id"] is not None:
                write_accesses.append(edit_log_data["api_key_id"])
    if write_access in write_accesses:
        write_accesses.remove(write_access)
        set_write_accesses_by_hash(
            cursor, entry_hash, write_accesses, edited_by, api_key_id
        )


def normalize_write_access(write_access_data: dict | sqlite3.Row | tuple) -> dict:
    if isinstance(write_access_data, tuple):
        return convert_write_access_to_dict(write_access_data)

    if write_access_data["entry_hash"] is None:
        entry_hash_str = None
    elif isinstance(write_access_data["entry_hash"], str):
        entry_hash_str = bytes.fromhex(write_access_data["entry_hash"]).hex()
    else:
        entry_hash_str = bytes(write_access_data["entry_hash"]).hex()

    if write_access_data["entry_uuid"] is None:
        entry_uuid_str = None
    elif isinstance(write_access_data["entry_uuid"], uuid.UUID):
        entry_uuid_str = str(write_access_data["entry_uuid"])
    elif isinstance(write_access_data["entry_uuid"], bytes):
        entry_uuid_str = str(uuid.UUID(bytes=write_access_data["entry_uuid"]))
    else:
        entry_uuid_str = str(uuid.UUID(write_access_data["entry_uuid"]))

    return {
        "entry_hash": entry_hash_str,
        "entry_uuid": entry_uuid_str,
        "write_access": str(write_access_data["write_access"])
        if write_access_data["write_access"] is not None
        else None,
        "timestamp": float(write_access_data["timestamp"]),
        "edited_by": str(write_access_data["edited_by"]),
        "api_key_id": str(write_access_data["api_key_id"])
        if write_access_data["api_key_id"] is not None
        else None,
    }


def calculate_write_access_hash(write_access_data: dict | sqlite3.Row | tuple) -> bytes:
    hashable_dict = normalize_write_access(write_access_data)
    hashable_bytes = rfc8785.dumps(hashable_dict)
    return hashlib.sha256(hashable_bytes).digest()


def convert_write_access_to_tuple(write_access_data: dict | sqlite3.Row):
    write_access_dict = normalize_write_access(write_access_data)
    return (
        bytes.fromhex(write_access_dict["entry_hash"])
        if write_access_dict["entry_hash"] is not None
        else None,
        uuid.UUID(write_access_dict["entry_uuid"]).bytes
        if write_access_dict["entry_uuid"] is not None
        else None,
        write_access_dict["write_access"],
        write_access_dict["timestamp"],
        write_access_dict["edited_by"],
        write_access_dict["api_key_id"],
        calculate_write_access_hash(write_access_dict),
    )


def convert_write_access_to_dict(write_access_tuple: sqlite3.Row | tuple) -> dict:
    write_access_dict = {
        "entry_hash": write_access_tuple[0],
        "entry_uuid": write_access_tuple[1],
        "write_access": write_access_tuple[2],
        "timestamp": write_access_tuple[3],
        "edited_by": write_access_tuple[4],
        "api_key_id": write_access_tuple[5],
    }
    return normalize_write_access(write_access_dict)


def _delete_outdated_write_access_if_not_in_archive_mode(cursor: sqlite3.Cursor):
    if (
        "quasilattice" in quasilattice.config
        and "archive_mode" in quasilattice.config["quasilattice"]
        and not quasilattice.config["quasilattice"]["archive_mode"]
    ):
        # delete outdated write_access rows
        cursor.execute(
            """
            DELETE FROM write_access AS write_access1
            WHERE write_access1.timestamp < (
                SELECT MAX(timestamp) FROM write_access
                WHERE 
                (write_access1.entry_uuid IS NOT NULL
                    AND entry_hash IS NULL
                    AND entry_uuid = write_access1.entry_uuid)
                OR
                (write_access1.entry_hash IS NOT NULL
                    AND entry_uuid IS NULL
                    AND entry_hash = write_access1.entry_hash)
                )
            )
            """
        )


# endregion

# region small_files

# TODO: implement small_files

# endregion


# region referenced_files
def referenced_file(cursor: sqlite3.Cursor, file_hash: bytes) -> str | None:
    """Return a path to a valid referenced file or None."""

    cursor.execute(
        "SELECT time_file_modified, referenced_file_path FROM referenced_files WHERE file_hash = ?",
        (file_hash,),
    )
    row = cursor.fetchone()

    if row is None:
        return None

    time_file_modified = row["time_file_modified"]
    file_path = row["referenced_file_path"]

    if not os.path.isfile(file_path):
        file_path = os.path.abspath(file_path)
        if not os.path.isfile(file_path):
            return None

    if (
        int(os.path.getmtime(file_path)) != time_file_modified
    ):  # check if the file was modified
        sha256 = hashlib.sha256()
        try:
            with open(file_path, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    sha256.update(chunk)
        except OSError:
            return None  # failed to calculate hash
        if sha256.digest() == file_hash:
            reference_file(cursor, file_hash, file_path, False)  # update reference
        else:
            return None  # hash doesn't match
    return file_path


def reference_file(
    cursor: sqlite3.Cursor, file_hash: bytes, path_to_file: str, verify: bool = True
) -> bool:
    path_to_file = os.path.abspath(path_to_file)

    if not os.path.isfile(path_to_file):
        return False

    if verify:
        sha256 = hashlib.sha256()
        try:
            with open(path_to_file, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    sha256.update(chunk)
        except OSError:
            return False  # failed to calculate hash
        if sha256.digest() != file_hash:
            return False  # hash doesn't match

    cursor.execute(
        "INSERT OR REPLACE INTO referenced_files VALUES(?, ?, ?) ",
        (file_hash, int(os.path.getmtime(path_to_file)), path_to_file),
    )

    return True


def file_dir_for_hash(file_hash: bytes) -> str:
    """Returns the file directory to store a file with sha256 hash equal to file_hash."""
    return os.path.join(
        quasilattice.config["quasilattice"]["files_dir"], file_hash.hex()[0:3]
    )


# endregion


# region metadata_tree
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


# endregion
