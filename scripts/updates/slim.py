#!/usr/bin/env python3
"""The library as the weekly job needs it, and as it may stand in a public folder.

    python3 -I scripts/updates/slim.py regs.db regs-VERSION.db.xz

Acts and regulations stay whole (Open Government Licence - Canada). Of Transport Canada's
documents only numbers and headings stay: their text and pictures go, because some hold
parts that others gave permission for. What the search needs from them is a count of words.
"""
import lzma
import pathlib
import shutil
import sqlite3
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "content"))
import build  # noqa: E402
import searchwords  # noqa: E402

THEIRS = "SELECT id FROM documents WHERE source_name<>'Justice Canada'"


def slim(full, out):
    with tempfile.TemporaryDirectory() as place:
        copy = pathlib.Path(place) / "slim.db"
        shutil.copyfile(full, copy)
        db = sqlite3.connect(copy)
        search = searchwords.load()
        before = build.tally(db, search)
        db.execute(f"UPDATE sections SET body='',history='' WHERE document_id IN ({THEIRS})")
        db.execute(f"DELETE FROM definitions WHERE section_id IN (SELECT id FROM sections WHERE document_id IN ({THEIRS}))")
        db.execute("DELETE FROM figures")
        after = build.tally(db, search)
        db.execute("CREATE TABLE words_elsewhere(word TEXT PRIMARY KEY, uses INTEGER NOT NULL)")
        db.executemany("INSERT INTO words_elsewhere VALUES(?,?)", sorted((w, n - after.get(w, 0)) for w, n in before.items() if n > after.get(w, 0)))
        # The index is a text of its own, so it is made again from what is left.
        db.execute("INSERT INTO sections_fts(sections_fts) VALUES('delete-all')")
        db.executemany("INSERT INTO sections_fts(rowid,number,title,context,aliases,body) VALUES(?,?,?,?,?,?)", [row[:6] for row in build.indexed(db, search)])
        db.commit()
        db.execute("VACUUM")
        db.close()
        with copy.open("rb") as plain, lzma.open(out, "wb", preset=9) as packed:
            shutil.copyfileobj(plain, packed)
    print(out, pathlib.Path(out).stat().st_size, "bytes")


if __name__ == "__main__":
    slim(*sys.argv[1:3])
