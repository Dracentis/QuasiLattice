from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
import typing
import uuid

import rfc8785

import quasilattice
import quasilattice.database.aliases

logger = logging.getLogger("quasilattice")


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
    entry_ids = quasilattice.database.aliases.resolve_entry_aliases(cursor, entry_ids, limit)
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