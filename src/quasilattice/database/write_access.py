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
    entry_ids = quasilattice.database.aliases.resolve_entry_aliases(cursor, entry_ids, limit)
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