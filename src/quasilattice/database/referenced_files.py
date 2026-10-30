from __future__ import annotations

import hashlib
import os
import sqlite3

import quasilattice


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