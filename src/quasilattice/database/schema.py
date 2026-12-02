from __future__ import annotations

import contextlib
import logging
import os
import sqlite3

import quasilattice
import quasilattice.database.info

CURRENT_SCHEMA_VERSION = 2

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
    cursor.execute("""SELECT name FROM sqlite_master WHERE type='table' AND name='info';""")
    if cursor.fetchone() is None:
        cursor.execute("CREATE TABLE info(key TEXT PRIMARY KEY NOT NULL, value TEXT)")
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
    cursor.execute("""SELECT name FROM sqlite_master WHERE type='table' AND name='users';""")
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE users (
                name TEXT PRIMARY KEY NOT NULL,
                password_hash TEXT,
                is_admin INTEGER NOT NULL,
                can_create_entries INTEGER NOT NULL,
            )""")

    # create api_keys table
    cursor.execute("""SELECT name FROM sqlite_master WHERE type='table' AND name='api_keys';""")
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE api_keys (
                id TEXT PRIMARY KEY NOT NULL,
                key_hash TEXT NOT NULL,
                owner TEXT NOT NULL REFERENCES users(name) ON DELETE CASCADE,
                can_create_entries INTEGER NOT NULL,
                note TEXT
            )""")
        cursor.execute("""
            CREATE INDEX index_api_keys_owner_time ON api_keys(owner);
        """)

    # create entries table
    cursor.execute("""SELECT name FROM sqlite_master WHERE type='table' AND name='entries';""")
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE entries (
                hash BLOB PRIMARY KEY NOT NULL,
                uuid BLOB,
                timestamp FLOAT,
                data BLOB,
                data_zstd BLOB,
                CHECK (data IS NULL OR data_zstd IS NULL)
            )""")
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS index_entries_uuid_time_hash ON entries(uuid, timestamp DESC, hash DESC)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS index_entries_access_hash_time ON entries(hash DESC)
        """)

    # create edit_log table
    cursor.execute("""SELECT name FROM sqlite_master WHERE type='table' AND name='edit_log';""")
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE edit_log (
                entry_hash BLOB NOT NULL,
                entry_uuid BLOB,
                is_deletion INTEGER NOT NULL,
                timestamp FLOAT NOT NULL,
                edited_by TEXT,
                api_key_id TEXT,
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

    # create read_access table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='read_access';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE read_access (
                entry_hash BLOB REFERENCES entries(hash) ON DELETE CASCADE,
                entry_uuid BLOB,
                user_name TEXT REFERENCES users(name) ON DELETE CASCADE,
                api_key_id TEXT REFERENCES api_keys(id) ON DELETE CASCADE,
                PRIMARY KEY (entry_hash, entry_uuid, user_name, api_key_id)
                CHECK (
                    (entry_hash IS NULL OR entry_uuid IS NULL) AND
                    (user_name IS NULL OR api_key_id IS NULL)
                )
            )""")
        cursor.execute("""
            CREATE INDEX index_read_access_entry_uuid ON read_access(entry_uuid);
        """)
        cursor.execute("""
            CREATE INDEX index_read_access_user_name ON read_access(user_name);
        """)
        cursor.execute("""
            CREATE INDEX index_read_access_api_key_id ON read_access(api_key_id);
        """)

    # create write_access table
    cursor.execute(
        """SELECT name FROM sqlite_master WHERE type='table' AND name='write_access';"""
    )
    if cursor.fetchone() == None:
        cursor.execute("""
            CREATE TABLE write_access (
                entry_hash BLOB REFERENCES entries(hash) ON DELETE CASCADE,
                entry_uuid BLOB,
                user_name TEXT REFERENCES users(name) ON DELETE CASCADE,
                api_key_id TEXT REFERENCES api_keys(id) ON DELETE CASCADE,
                PRIMARY KEY (entry_hash, entry_uuid, user_name, api_key_id)
                CHECK (
                    (entry_hash IS NULL OR entry_uuid IS NULL) AND
                    (user_name IS NULL OR api_key_id IS NULL)
                )
            )""")
        cursor.execute("""
            CREATE INDEX index_write_access_entry_uuid ON write_access(entry_uuid);
        """)
        cursor.execute("""
            CREATE INDEX index_write_access_user_name ON write_access(user_name);
        """)
        cursor.execute("""
            CREATE INDEX index_write_access_api_key_id ON write_access(api_key_id);
        """)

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
                FOREIGN KEY (parent_uuid) REFERENCES metadata_tree(uuid)
            )""")
        cursor.execute("""
            CREATE INDEX index_metadata_tree_entry_hash_key ON metadata_tree(entry_hash, key)
        """)
        cursor.execute("""
            CREATE INDEX index_metadata_tree_key_entry_hash ON metadata_tree(key, entry_hash)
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
