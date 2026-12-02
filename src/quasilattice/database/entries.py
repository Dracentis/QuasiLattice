from __future__ import annotations

from quasilattice.http.auth import get_read_access
import datetime
import hashlib
import json
import logging
import numbers
import os
import sqlite3
import time
import typing
import uuid

import msgpack
import rfc8785
import zstandard

import quasilattice
import quasilattice.database.aliases
import quasilattice.database.api_keys
import quasilattice.database.edit_log
import quasilattice.database.metadata_tree
import quasilattice.database.read_access
import quasilattice.database.referenced_files

logger = logging.getLogger("quasilattice")

# region read (by UUID)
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
# endregion


# region read (by hash)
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
            (entry_hash, entry_hash, entry_hash),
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
                WHERE entry_hash = entries.hash
                ORDER BY timestamp DESC, is_deletion ASC, entry_hash DESC
                LIMIT 1
              ) = 0
            """,
            (entry_hash, entry_hash, entry_hash),
        )
    return cursor.fetchone()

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
# endregion


# region read (by ID)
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
        entry_id = quasilattice.database.aliases.resolve_entry_alias(cursor, entry_id)
    if len(entry_id) == 16:
        entry_row = read_entry_row_by_uuid(cursor, entry_id, include_deleted)
        if entry_row is not None:
            return entry_row
    return read_entry_row_by_hash(cursor, entry_id, include_deleted)


def read_entries_by_ids(
    cursor: sqlite3.Cursor,
    entry_ids: typing.Iterable[uuid.UUID | str | bytes],
    limit: int = 500,
    include_deleted: bool = False,
) -> dict[str, dict | list | str | float | int | bool | bytes | None]:
    """Returns a (not deleted) entry by alias or None."""
    # TODO: add auth
    entry_ids = quasilattice.database.aliases.resolve_entry_aliases(cursor, entry_ids, limit)
    entry_uuids = [id for id in set(entry_ids.values()) if len(id) == 16]
    entry_hashes = [
        id for id in set(entry_ids.values()) if len(id) == 32 or len(id) == 16
    ]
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
# endregion


# region read (all entries)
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


def read_all_entries_uuids(cursor: sqlite3.Cursor, limit: int = 500) -> list[bytes]:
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



def read_all_entries_hashes(cursor: sqlite3.Cursor, limit: int = 500) -> list[bytes]:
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
# endregion


# region read (hashlist)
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
# endregion

# region read (by filter)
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
    auth_filter, auth_parameters = _generate_auth_filter(
        require_read_access, user, api_key_ids
    )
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
    require_read_access: bool,
    user: str | None = None,
    api_key_ids: list[str] | None = None,
):
    auth_filter = ""
    auth_parameters = []
    if require_read_access:
        auth_filter_parts = []
        if user is not None:
            auth_filter_parts.append("read_access LIKE ?")
            auth_parameters.append(rfc8785.dumps(user).decode("utf-8"))
        if api_key_ids is not None:
            for api_key_id in api_key_ids:
                auth_filter_parts.append("read_access LIKE ?")
                auth_parameters.append(rfc8785.dumps(api_key_id).decode("utf-8"))
        if len(auth_filter_parts) > 0:
            auth_filter = "(" + " OR ".join(auth_filter_parts) + ") AND"
        else:
            auth_filter = "read_access = '[]' AND"
    return auth_filter, auth_parameters
# endregion


# region write
def write_entry(
    cursor: sqlite3.Cursor,
    entry: typing.Mapping | typing.Sequence | str | float | bool | bytes,
    require_access: bool = False,
    user: str | None = None,
    api_key_ids: list[str] | None = None,
) -> bytes:
    if user is None:
        user = ""
        api_key_id = None
        if len(api_key_hashes) > 0:
            api_key_rows = quasilattice.database.api_keys.read_api_keys_by_id(cursor, api_key_ids)
            api_key_row = next((row for row in api_key_rows if row["can_create_entries"]), None)
            if api_key_row == None:
                user = api_key_row["user"]
                api_key_id = api_key_row["id"]
            elif require_access:
                raise PermissionError("Unauthorized") # TODO: add write access check
                user = api_key_rows[0]["owner"]
                api_key_id = api_key_rows[0]["id"]
    else:
        edited_by = user
        api_key_id = None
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
        file_dir = quasilattice.database.referenced_files.file_dir_for_hash(entry_hash)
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
        timestamp = time.time()
        if (
            "quasilattice" in quasilattice.config
            and "archive_mode" in quasilattice.config["quasilattice"]
            and not quasilattice.config["quasilattice"]["archive_mode"]
        ):
            # delete outdated entries from edit_log
            if entry_uuid is not None:
                cursor.execute(
                    "DELETE FROM edit_log WHERE entry_uuid = ? AND timestamp < ?",
                    (entry_uuid, timestamp),
                )
            else:
                cursor.execute(
                    "DELETE FROM edit_log WHERE entry_hash = ? AND timestamp < ?",
                    (entry_hash, timestamp),
                )
        quasilattice.database.edit_log.write_edit_log(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": entry_uuid,
                "is_deletion": False,
                "timestamp": timestamp,
                "edited_by": edited_by,
                "api_key_id": api_key_id,
                "read_access": read_access_str,
            },
        )
        quasilattice.database.edit_log.update_edit_log_read_accesses(cursor, entry_uuid, entry_hash, read_access_str)

    # write metadata
    if isinstance(entry, typing.Mapping):
        for key, value in entry.items():
            quasilattice.database.metadata_tree.write_metadata_tree_rows_by_key_value(
                cursor, entry_hash, entry_timestamp, key, value
            )

    if entry_uuid is not None:
        return entry_uuid
    return entry_hash
# endregion


# region delete
def delete_entry_by_uuid(
    cursor: sqlite3.Cursor,
    entry_uuid: bytes,
    edited_by: str,
    api_key_id: str | None = None,
):
    # TODO: add auth
    # TODO: figure out what to do with edit_log
    entry_version_hashes = read_entry_version_hashes(cursor, entry_uuid)
    current_time = time.time()
    for entry_hash in entry_version_hashes:
        quasilattice.database.edit_log.write_edit_log(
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
    # TODO: figure out what to do with edit_log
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
        quasilattice.database.edit_log.write_edit_log(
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
        quasilattice.database.edit_log.write_edit_log(
            cursor,
            {
                "entry_hash": entry_hash,
                "entry_uuid": entry_row["uuid"],
                "is_deletion": True,
                "timestamp": time.time(),
                "edited_by": edited_by,
                "api_key_id": api_key_id,
                "read_access": quasilattice.database.read_access.read_read_accesses_by_hash(cursor, entry_hash, edited_by, api_key_id),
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
        quasilattice.database.edit_log.write_edit_log(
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
# endregion


# region helper functions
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
        WHERE ((edit_log.entry_uuid = ? ) OR (edit_log.entry_hash = ?) 
                OR ( SUBSTR(edit_log.entry_hash,1,16) = ? ) 
                OR ( SUBSTR(edit_log.entry_hash,17,16) = ? ))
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
        (entry_id, entry_id, entry_id, entry_id),
    )
    return cursor.fetchone() is not None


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
        file_dir = quasilattice.database.referenced_files.file_dir_for_hash(entry_row["hash"])
        file_path = os.path.join(file_dir, entry_row["hash"].hex() + ".file")
        if os.path.isfile(file_path):
            with open(file_path, "rb") as file:
                raw_bytes = file.read()
        else:
            file_path = quasilattice.database.referenced_files.referenced_file(cursor, entry_row["hash"])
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
        read_accesses = quasilattice.database.read_access.read_read_accesses_by_uuid(
            cursor, entry_uuid, edited_by, api_key_id
        )
    else:
        read_accesses = quasilattice.database.read_access.read_read_accesses_by_hash(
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