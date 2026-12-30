#!/usr/bin/env python3
"""Make, apply and judge an update: a small SQLite file with only the rows that differ from one library to the next.

    python3 -I scripts/updates/patch.py make  --base OLD.db --new NEW.db --out DIR [--accept]
    python3 -I scripts/updates/patch.py apply --base OLD.db --patch FILE --out NEW.db

An update is data, never code. The app applies it to a copy of the library inside
the app, checks the result against the numbers in the notice, and only then uses it.
`make` stops when the new library looks wrong; --accept is for a person who looked.
"""
import argparse
import hashlib
import json
import pathlib
import shutil
import sqlite3
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "content"))
import build  # noqa: E402
import searchwords  # noqa: E402

META = "id,document_id,parent_id,key,kind,number,title,context,status,history,inforce,level,sort_order"
KEYED = {"documents": "id", "words": "word", "phrases": "id", "figures": "key"}
WHOLE = ("links", "changes", "aliases", "synonyms")
LARGEST = 6_000_000
# An update speaks only for the acts and regulations. Transport Canada's documents stay as the app has them.
JUSTICE = "SELECT s.id FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.source_name='Justice Canada'"


def columns(db, table):
    return [r[1] for r in db.execute(f"PRAGMA table_info({table})")]


def written(db):
    """The search index as far as the tables show it, to find entries whose words changed."""
    phrases = {}
    for phrase, document, number in db.execute("SELECT phrase,document,number FROM aliases ORDER BY rowid"):
        phrases.setdefault(phrase, []).append((document, number))
    said = dict(db.execute("SELECT id,said FROM phrases"))
    ours = {i for (i,) in db.execute(JUSTICE)}
    return {row[0]: (row[1:6], said.get(row[0], "")) for row in build.indexed(db, {"aliases": list(phrases.items()), "phrases": {}}) if row[0] in ours}


def facts(db):
    """What the app counts after it applied an update."""
    one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "documents": one("SELECT count(*) FROM documents"), "sections": one("SELECT count(*) FROM sections"),
        "letters": one(f"SELECT sum(length(body)+length(title)+length(number)) FROM sections WHERE id IN ({JUSTICE})"), "order": one("SELECT sum(sort_order*(id%1000)) FROM sections"),
        "indexed": one(f"SELECT count(*) FROM sections_fts_docsize WHERE id IN ({JUSTICE})"), "definitions": one(f"SELECT count(*) FROM definitions WHERE section_id IN ({JUSTICE})"), "words": one("SELECT count(*) FROM words"),
    }


def make(base_file, new_file, out, before_file=None):
    """before_file: the library pilots have now, when that is newer than the one inside the app."""
    base, new = sqlite3.connect(base_file), sqlite3.connect(new_file)
    version = {name: db.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()[0] for name, db in (("from", base), ("to", new))}
    out.mkdir(parents=True, exist_ok=True)
    file = out / f"{version['from']}-to-{version['to']}.patch"
    file.unlink(missing_ok=True)
    db = sqlite3.connect(file)
    db.execute("CREATE TABLE info(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.executemany("INSERT INTO info VALUES(?,?)", [*version.items(), ("schema", "3")])
    # Rules: where they stand, and their text, apart. One new rule moves every rule after it, but not their text.
    # Only the acts and regulations: a later app can hold Transport Canada's documents in another shape.
    ours = f"FROM sections WHERE id IN ({JUSTICE})"
    old = {r[0]: r for r in base.execute(f"SELECT {META} {ours}")}
    now = {r[0]: r for r in new.execute(f"SELECT {META} {ours}")}
    old_text = dict(base.execute(f"SELECT id,body {ours}"))
    text = dict(new.execute(f"SELECT id,body {ours}"))
    db.execute("CREATE TABLE gone(id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO gone VALUES(?)", [(i,) for i in old if i not in now])
    db.execute(f"CREATE TABLE placed({META.replace('id,', 'id INTEGER PRIMARY KEY,', 1)})")
    db.executemany(f"INSERT INTO placed VALUES({','.join('?' * 13)})", [r for i, r in now.items() if old.get(i) != r])
    db.execute("CREATE TABLE bodies(id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    db.executemany("INSERT INTO bodies VALUES(?,?)", [(i, b) for i, b in text.items() if i not in old or old_text[i] != b])
    # The search index.
    before, after = written(base), written(new)
    changed = {i for i in after if before.get(i) != after[i]}
    db.execute("CREATE TABLE unindex(id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO unindex VALUES(?)", [(i,) for i in before if i not in after or i in changed])
    db.execute("CREATE TABLE indexed(id INTEGER PRIMARY KEY, number, title, context, aliases, body)")
    db.executemany("INSERT INTO indexed VALUES(?,?,?,?,?,?)", [row[:6] for row in build.indexed(new, searchwords.load()) if row[0] in changed])
    for table, key in KEYED.items():
        names = columns(new, table)
        at = names.index(key)
        only = {"documents": " WHERE source_name='Justice Canada'", "phrases": f" WHERE id IN ({JUSTICE})", "figures": " WHERE 0"}.get(table, "")
        had = {r[at]: r for r in base.execute(f"SELECT * FROM {table}{only}")}
        has = {r[at]: r for r in new.execute(f"SELECT * FROM {table}{only}")}
        db.execute(f"CREATE TABLE {table}_gone(key PRIMARY KEY) WITHOUT ROWID")
        db.executemany(f"INSERT INTO {table}_gone VALUES(?)", [(k,) for k, r in had.items() if has.get(k) != r])
        db.execute(f"CREATE TABLE {table}({','.join(names)})")
        db.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(names))})", [r for k, r in has.items() if had.get(k) != r])
    db.execute("CREATE TABLE whole(name TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE definitions(term, section_id, body)")
    meanings = [d.execute(f"SELECT term,section_id,body FROM definitions WHERE section_id IN ({JUSTICE}) ORDER BY section_id,term,body").fetchall() for d in (base, new)]
    if meanings[0] != meanings[1]:
        db.execute("INSERT INTO whole VALUES('definitions')")
        db.executemany("INSERT INTO definitions VALUES(?,?,?)", meanings[1])
    for table in WHOLE:
        names = columns(new, table)
        rows = new.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
        db.execute(f"CREATE TABLE {table}({','.join(names)})")
        if rows != base.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall():
            db.execute("INSERT INTO whole VALUES(?)", (table,))
            db.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(names))})", rows)
    db.commit()
    db.execute("VACUUM")
    db.close()
    data = file.read_bytes()
    trial = out / "applied.db"
    check = apply(base_file, file, trial)
    trial.unlink()
    notice = {
        "schema": 3, **version, "file": file.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "check": check,
        "current_to": new.execute("SELECT max(current_to) FROM documents WHERE source_name='Justice Canada'").fetchone()[0],
        "rules": len([i for i in text if i in old and old_text[i] != text[i] or i not in old]),
    }
    return file, notice, doubts(sqlite3.connect(before_file) if before_file else base, new, notice)


def doubts(base, new, notice):
    """Reasons a person should look before pilots get this."""
    found = []
    count = lambda db, sql: db.execute(sql).fetchone()[0]  # noqa: E731
    live = "SELECT count(*) FROM sections WHERE status='' AND body<>''"
    if count(new, live) < count(base, live) - 60:
        found.append(f"rules in force fell from {count(base, live)} to {count(new, live)}")
    lost = {r[0] for r in base.execute("SELECT code FROM documents")} - {r[0] for r in new.execute("SELECT code FROM documents")}
    if lost:
        found.append(f"documents are missing: {', '.join(sorted(lost)[:5])}")
    dates = dict(base.execute("SELECT id,current_to FROM documents WHERE source_name='Justice Canada'"))
    back = [code for id_, code, date in new.execute("SELECT id,code,current_to FROM documents WHERE source_name='Justice Canada'") if date < dates.get(id_, "")]
    if back:
        found.append(f"dates went backwards: {', '.join(back[:5])}")
    had = dict(base.execute("SELECT id,body FROM sections"))
    changed = sum(had.get(i) != body for i, body in new.execute("SELECT id,body FROM sections"))
    if changed > 400:
        found.append(f"{changed} entries changed at once")
    if notice["bytes"] > LARGEST:
        found.append(f"the file is {notice['bytes']:,} bytes")
    empty = [n for (n,) in new.execute("SELECT number FROM sections WHERE status='' AND kind='section' AND body='' AND document_id=47")]
    if empty:
        found.append(f"rules without text: {', '.join(empty[:5])}")
    return found


# The same steps as lib/library-patch.ts in the app. The test applies both and compares.
STEPS = [
    "DELETE FROM sections_fts WHERE rowid IN (SELECT id FROM patch.unindex)",
    f"DELETE FROM definitions WHERE 'definitions' IN (SELECT name FROM patch.whole) AND section_id IN ({JUSTICE})",
    "DELETE FROM sections WHERE id IN (SELECT id FROM patch.gone)",
    f"""INSERT INTO sections({META},body) SELECT {','.join('p.' + c for c in META.split(','))},b.body FROM patch.placed p JOIN patch.bodies b ON b.id=p.id
        WHERE p.id NOT IN (SELECT id FROM sections)""",
    "UPDATE sections SET " + ",".join(f"{c}=p.{c}" for c in META.split(",")[1:]) + " FROM patch.placed p WHERE p.id=sections.id",
    "UPDATE sections SET body=b.body FROM patch.bodies b WHERE b.id=sections.id",
    "INSERT INTO definitions(term,section_id,body) SELECT term,section_id,body FROM patch.definitions",
    "INSERT INTO sections_fts(rowid,number,title,context,aliases,body) SELECT id,number,title,context,aliases,body FROM patch.indexed",
    *[step for table, key in KEYED.items() for step in (
        f"DELETE FROM {table} WHERE {key} IN (SELECT key FROM patch.{table}_gone)", f"INSERT INTO {table} SELECT * FROM patch.{table}")],
    *[step for table in WHOLE for step in (
        f"DELETE FROM {table} WHERE '{table}' IN (SELECT name FROM patch.whole)", f"INSERT INTO {table} SELECT * FROM patch.{table}")],
    "UPDATE meta SET value=(SELECT value FROM patch.info WHERE key='to') WHERE key='data_version'",
]


def apply(base_file, patch_file, out):
    shutil.copyfile(base_file, out)
    db = sqlite3.connect(out)
    db.execute("ATTACH ? AS patch", (str(patch_file),))
    if db.execute("SELECT value FROM patch.info WHERE key='from'").fetchone() != db.execute("SELECT value FROM meta WHERE key='data_version'").fetchone():
        raise SystemExit("This update is for another library.")
    for step in STEPS:
        db.execute(step)
    db.commit()
    db.execute("DETACH patch")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise SystemExit("The updated library points at rules it does not have.")
    return facts(db)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["make", "apply"])
    parser.add_argument("--base", type=pathlib.Path, required=True)
    parser.add_argument("--new", type=pathlib.Path)
    parser.add_argument("--patch", type=pathlib.Path)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--accept", action="store_true", help="a person looked at the reasons and says it is right")
    args = parser.parse_args()
    if args.what == "apply":
        print(json.dumps(apply(args.base, args.patch, args.out)))
        return
    file, notice, reasons = make(args.base, args.new, args.out)
    trial = args.out / "trial.db"
    result = apply(args.base, file, trial)
    trial.unlink()
    if result != notice["check"]:
        raise SystemExit(f"The update does not give the new library: {result} instead of {notice['check']}")
    if reasons and not args.accept:
        raise SystemExit("Held back, a person should look: " + "; ".join(reasons))
    (args.out / f"{notice['from']}.json").write_text(json.dumps(notice, indent=1) + "\n")
    print(f"{notice['rules']} entries, {notice['bytes']:,} bytes, {notice['from']} to {notice['to']}")


if __name__ == "__main__":
    main()
