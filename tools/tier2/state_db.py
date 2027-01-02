"""Tier 2 work queue. Completed Tier 1 assets are terminal here."""
import sqlite3
from contextlib import closing

from tools.phase2.state_db import NEXT as TIER1_NEXT, TABLES

NEXT = {status: targets - {"phase1_done"} for status, targets in TIER1_NEXT.items()
        if status != "phase1_done"}
NEXT["tier1_done"] = set()


def connect(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys=ON")
    for table in TABLES.values():
        db.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
            id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN {tuple(NEXT)}))""")
    db.execute("""CREATE TABLE IF NOT EXISTS item_textures (
        item_id TEXT NOT NULL REFERENCES items(id), texture_id TEXT NOT NULL REFERENCES textures(id),
        role TEXT NOT NULL, property TEXT NOT NULL,
        PRIMARY KEY(item_id, texture_id, role, property))""")
    return db


def transition(db, kind, key, target):
    table = TABLES[kind]
    row = db.execute(f"SELECT status FROM {table} WHERE id=?", (key,)).fetchone()
    if not row:
        raise KeyError(key)
    if target not in NEXT[row[0]]:
        raise ValueError(f"Invalid transition {row[0]} -> {target}")
    if not db.execute(f"UPDATE {table} SET status=? WHERE id=? AND status=?",
                      (target, key, row[0])).rowcount:
        raise RuntimeError("Concurrent state update")


def synchronize(path, report):
    with closing(connect(path)) as db, db:
        for table, records in (("items", report["templates"]), ("textures", report["textures"])):
            db.executemany(f"""INSERT INTO {table} VALUES (?,?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                status=CASE WHEN status IN ('discovered','tier1_done')
                    OR excluded.status='tier1_done' THEN excluded.status ELSE status END""",
                           ((k, r["name"], r["status"]) for k, r in records.items()))
            states = dict(db.execute(f"SELECT id,status FROM {table}"))
            for k, record in records.items():
                record["status"] = states[k]
        db.execute("DELETE FROM item_textures")
        db.executemany("""INSERT OR IGNORE INTO item_textures VALUES
                       (:templateId,:texture,:role,:property)""", report["bindings"])
