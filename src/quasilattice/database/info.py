from __future__ import annotations

import logging
import sqlite3

import quasilattice
import quasilattice.database.schema

logger = logging.getLogger("quasilattice")


def update_info(cursor: sqlite3.Cursor):
    """Updates and reads from the info table."""
    cursor.execute(
        "SELECT * FROM info WHERE key = ?",
        ("database_schema_version",),
    )
    database_schema_version_row = cursor.fetchone()
    if database_schema_version_row is None or database_schema_version_row[
        "value"
    ] != str(quasilattice.database.schema.CURRENT_SCHEMA_VERSION):  # mismatching schema version
        found = (
            None
            if database_schema_version_row is None
            else database_schema_version_row["value"]
        )
        if int(found) < quasilattice.database.schema.CURRENT_SCHEMA_VERSION:
            # update schema version
            cursor.execute(
                "INSERT OR REPLACE INTO info VALUES(?, ?) ",
                ("database_schema_version", quasilattice.database.schema.CURRENT_SCHEMA_VERSION),
            )
        else:
            # schema version from the future!!
            logger.critical(
                f"Expected database schema version {quasilattice.database.schema.CURRENT_SCHEMA_VERSION}, found {found}"
            )
            raise RuntimeError(
                f"Expected database schema version {quasilattice.database.schema.CURRENT_SCHEMA_VERSION}, found {found}"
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