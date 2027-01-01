"""Durable Tier 1 work queue. A rescan preserves manual progress."""
import sqlite3
from contextlib import closing
from pathlib import Path

NEXT = {
    "discovered": {"extracted", "phase1_done"},
    "extracted": {"ready_track_a", "ready_track_b", "phase1_done", "no_text"},
    "no_text": {"extracted"},
    "ready_track_a": {"ready_track_b", "qa_passed", "no_text"},
    "ready_track_b": {"ready_track_a", "qa_passed"},
    "phase1_done": {"qa_passed"},
    "qa_passed": {"released"},
    "released": set(),
}
TABLES = {"item": "items", "texture": "textures"}


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    # SQLite cannot extend CHECK in place. Rebuild legacy parents atomically
    # and validate the existing item_textures links before committing.
    with db:
        for table in TABLES.values():
            row = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                             (table,)).fetchone()
            if row and "'no_text'" not in row[0]:
                if not db.in_transaction:
                    db.execute("BEGIN IMMEDIATE")
                db.execute(f"""CREATE TABLE {table}_new (
                    id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN {tuple(NEXT)}))""")
                db.execute(f"INSERT INTO {table}_new SELECT id,name,status FROM {table}")
                db.execute(f"DROP TABLE {table}")
                db.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
        if db.in_transaction and db.execute("PRAGMA foreign_key_check").fetchall():
            raise sqlite3.IntegrityError("Broken links in medical state migration")
    db.execute("PRAGMA foreign_keys=ON")
    for table in TABLES.values():
        db.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
            id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN {tuple(NEXT)}))""")
    db.execute("""CREATE TABLE IF NOT EXISTS item_textures (
        item_id TEXT REFERENCES items(id), texture_id TEXT REFERENCES textures(id),
        role TEXT NOT NULL, property TEXT NOT NULL,
        PRIMARY KEY(item_id, texture_id, role, property))""")
    return db


def transition(db: sqlite3.Connection, kind: str, key: str, target: str) -> None:
    table = TABLES[kind]
    row = db.execute(f"SELECT status FROM {table} WHERE id=?", (key,)).fetchone()
    if not row:
        raise KeyError(key)
    if target not in NEXT[row[0]]:
        raise ValueError(f"Invalid transition {row[0]} -> {target}")
    if not db.execute(f"UPDATE {table} SET status=? WHERE id=? AND status=?",
                      (target, key, row[0])).rowcount:
        raise RuntimeError("Concurrent state update")


def synchronize(path: Path, report: dict) -> None:
    """Keep historical keys for resumed work, refresh current graph and JSON states."""
    with closing(connect(path)) as db, db:
        for table, records in (("items", report["templates"]), ("textures", report["textures"])):
            for key, record in records.items():
                db.execute(f"""INSERT INTO {table} VALUES (?,?,?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                    status=CASE WHEN status='discovered'
                        OR (status='extracted' AND excluded.status='phase1_done')
                        THEN excluded.status ELSE status END""",
                           (key, record["name"], record["status"]))
            states = dict(db.execute(f"SELECT id,status FROM {table}"))
            for key, record in records.items():
                record["status"] = states[key]
        db.execute("DELETE FROM item_textures")
        db.executemany("""INSERT OR IGNORE INTO item_textures VALUES
                       (:templateId,:texture,:role,:property)""", report["bindings"])
