#!/usr/bin/env python3
"""Replaces the known credentials inside the blobs of one SQLite copy, also in the ones compressed with zstd.

  python3 scrub_blobs.py <copy.sqlite> <file with one credential in each line>

The SQL of essentials_backup.sh changes only text. OpenClaw compresses long parts of a conversation, and a credential
that a tool printed there went to the backup (30/12/2026). Each table is read, so a new column needs no change here.
Any error stops the backup. An archive with a checksum of its own no longer agrees with it after a change.
"""
import sqlite3
import sys

import zstandard

ZSTD = b"\x28\xb5\x2f\xfd"


def unpack(blob):
    return zstandard.ZstdDecompressor().stream_reader(blob, read_across_frames=True).read()


def scrub(db, values):
    con = sqlite3.connect(db)
    con.execute("pragma secure_delete=on")
    tables = con.execute("select name, sql from sqlite_master where type = 'table'").fetchall()
    virtual = [name for name, sql in tables if (sql or "").upper().startswith("CREATE VIRTUAL TABLE")]
    changed = 0
    for table, _ in tables:
        if table in virtual or any(table.startswith(v + "_") for v in virtual):  # their own tables: the SQL builds them again
            continue
        for column in [row[1] for row in con.execute(f'pragma table_info("{table}")')]:
            found = {}
            for (blob,) in con.execute(f'select "{column}" from "{table}" where typeof("{column}") = \'blob\''):
                packed = blob[:4] == ZSTD
                text = new = unpack(blob) if packed else blob
                for value in values:
                    new = new.replace(value, b"REDACTED")
                if new != text:
                    found[blob] = zstandard.ZstdCompressor().compress(new) if packed else new
            for blob, new in found.items():  # by value: a table can have no rowid
                changed += con.execute(f'update "{table}" set "{column}" = ? where "{column}" = ?', (new, blob)).rowcount
    con.commit()
    con.close()
    return changed


if __name__ == "__main__":
    with open(sys.argv[2], "rb") as fh:
        # the longest first: a value can be part of another one
        known = sorted((line for line in fh.read().split(b"\n") if line), key=len, reverse=True)
    n = scrub(sys.argv[1], known)
    if n:
        print(f"scrub_blobs: {n} blob(s) changed")
