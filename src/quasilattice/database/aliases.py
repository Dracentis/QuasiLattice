from __future__ import annotations

import hashlib
import logging
import math
import random
import sqlite3
import time
import typing
import uuid

import rfc8785

import quasilattice
import quasilattice.database.info

logger = logging.getLogger("quasilattice")


def read_aliases_by_uuid(cursor: sqlite3.Cursor, entry_uuid: bytes) -> list[str]:
    return [row["alias"] for row in read_alias_rows_by_uuid(cursor, entry_uuid)]


def read_alias_rows_by_uuid(
    cursor: sqlite3.Cursor, entry_uuid: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current alias rows for an entry by uuid."""
    #TODO: Add auth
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
    #TODO: Add auth
    return [row["alias"] for row in read_alias_rows_by_hash(cursor, entry_hash)]


def read_alias_rows_by_hash(
    cursor: sqlite3.Cursor, entry_hash: bytes
) -> list[sqlite3.Row]:
    """Returns a list of current alias rows for an entry by hash."""
    #TODO: Add auth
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
    #TODO: Add auth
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
    alias_row = read_alias_row(cursor, entry_alias) # TODO: Add auth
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
        alias_rows = read_alias_rows_by_alias(
            cursor, entry_aliases, limit
        ) # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    # TODO: Add auth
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
    quasilattice.database.info.update_info(cursor)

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