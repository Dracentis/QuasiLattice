from __future__ import annotations

import contextlib
import logging
import os
import sqlite3

import quasilattice
import quasilattice.database.info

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
            cursor = sql_connection.cursor()
            initialize_schema(cursor)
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


def initialize_schema(cursor: sqlite3.Cursor):
    # enforce foreign key constraints (off by default in sqlite)
    cursor.execute("PRAGMA foreign_keys = ON;")

    # create info table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='info';"""
    )
    if cursor.fetchone() is None:
        cursor.execute(
            "CREATE TABLE info(key TEXT PRIMARY KEY NOT NULL, value TEXT)"
        )
        cursor.execute(
            "INSERT OR REPLACE INTO info VALUES(?, ?) ",
            ("quasilattice_version_when_created", quasilattice.__version__),
        )
        cursor.execute(
            "INSERT OR REPLACE INTO info VALUES(?, ?) ",
            ("quasilattice_version", quasilattice.__version__),
        )
        cursor.execute(
            "INSERT OR REPLACE INTO info VALUES(?, ?) ",
            ("database_schema_version", CURRENT_SCHEMA_VERSION),
        )
    
    # create users table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='users';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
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
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='api_keys';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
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
        cursor.execute("""
            CREATE INDEX index_api_keys_owner_time ON api_keys(owner, timestamp DESC);
        """)

    # create entries table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='entries';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE entries (
                hash BLOB PRIMARY KEY NOT NULL,
                uuid BLOB,
                timestamp FLOAT,
                data BLOB,
                data_zstd BLOB,
                read_access TEXT,
                CHECK (data IS NULL OR data_zstd IS NULL)
            )""")
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS index_entries_uuid_time_hash ON entries(uuid, timestamp DESC, hash DESC)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS index_entries_access_uuid_time_hash ON entries(read_access, uuid, timestamp DESC, hash DESC)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS index_entries_access_hash_time ON entries(read_access, hash DESC)
        """)

    # create edit_log table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='edit_log';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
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
        cursor.execute("""
            CREATE INDEX index_edit_log_entry_uuid_time_hash
            ON edit_log(entry_uuid, timestamp DESC, is_deletion ASC, entry_hash DESC);
        """)
        cursor.execute("""
            CREATE INDEX index_edit_log_entry_time_hash
            ON edit_log(timestamp DESC, is_deletion ASC, entry_hash DESC);
        """)

    # create aliases table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='aliases';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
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
        cursor.execute(
            "CREATE INDEX index_aliases_entry_uuid ON aliases(entry_uuid, timestamp)"
        )
        cursor.execute(
            "CREATE INDEX index_aliases_entry_hash ON aliases(entry_hash, timestamp)"
        )

    # create read_access table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='read_access';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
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
        cursor.execute(
            "CREATE INDEX index_read_access_read_access ON read_access(read_access)"
        )
        cursor.execute(
            "CREATE INDEX index_read_access_timestamp ON read_access(timestamp)"
        )

    # create write_access table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='write_access';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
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
        cursor.execute(
            "CREATE INDEX index_write_access_write_access ON write_access(write_access)"
        )
        cursor.execute(
            "CREATE INDEX index_write_access_timestamp ON write_access(timestamp)"
        )

    # create referenced_files table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='referenced_files';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE referenced_files (
                file_hash BLOB PRIMARY KEY NOT NULL,
                time_file_modified INTEGER,
                referenced_file_path TEXT
            )""")
            
    # create metadata_tree table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='metadata_tree';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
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
        cursor.execute("""
            CREATE INDEX index_metadata_tree_entry_hash_key ON metadata_tree(entry_hash, key)
        """)
        cursor.execute("""
            CREATE INDEX index_metadata_tree_entry_key_hash ON metadata_tree(key, entry_hash)
        """)
    quasilattice.database.info.update_info(cursor)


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