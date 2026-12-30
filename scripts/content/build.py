#!/usr/bin/env python3
"""Build assets/data/regs.db: one row per rule, one source per document.

    python3 -I scripts/content/build.py --xml DIR --previous OLD.db --out NEW.db --version 2026.12.30

Acts and regulations come only from Justice Canada's XML (DIR holds one file per
document, named like the path on GitHub, for example eng/regulations/SOR-96-433.xml).
Standards, circulars, alerts and orders are carried over from the previous library
and cleaned; the wording is never touched. Needs only Python's own library.
"""
import argparse
import datetime
import hashlib
import json
import pathlib
import re
import sqlite3
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import justice  # noqa: E402
import meanings  # noqa: E402
import outline  # noqa: E402
import tidy  # noqa: E402

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE documents(
  id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, authority TEXT NOT NULL, code TEXT NOT NULL, title TEXT NOT NULL,
  category TEXT NOT NULL, status TEXT NOT NULL DEFAULT '', source_name TEXT NOT NULL, source_url TEXT NOT NULL,
  current_to TEXT NOT NULL, last_amended TEXT NOT NULL, retrieved_at TEXT NOT NULL, licence_note TEXT NOT NULL,
  sort_order INTEGER NOT NULL, hash TEXT NOT NULL);
CREATE TABLE sections(
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id), parent_id INTEGER,
  key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, number TEXT NOT NULL, title TEXT NOT NULL, context TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT '', body TEXT NOT NULL, history TEXT NOT NULL DEFAULT '', inforce TEXT NOT NULL DEFAULT '',
  level INTEGER NOT NULL, sort_order INTEGER NOT NULL);
CREATE INDEX sections_number ON sections(number);
CREATE INDEX sections_document ON sections(document_id, sort_order);
CREATE TABLE definitions(term TEXT NOT NULL, section_id INTEGER NOT NULL, body TEXT NOT NULL);
CREATE INDEX definitions_term ON definitions(term COLLATE NOCASE);
CREATE TABLE figures(key TEXT PRIMARY KEY, caption TEXT NOT NULL, source_url TEXT NOT NULL,
  mime TEXT NOT NULL, width INTEGER, height INTEGER, data BLOB NOT NULL);
CREATE TABLE links(id INTEGER PRIMARY KEY, authority TEXT NOT NULL, code TEXT NOT NULL, title TEXT NOT NULL,
  detail TEXT NOT NULL, url TEXT NOT NULL, words TEXT NOT NULL);
CREATE TABLE changes(id INTEGER PRIMARY KEY, date TEXT NOT NULL, section_id INTEGER NOT NULL, kind TEXT NOT NULL, by TEXT NOT NULL, before TEXT NOT NULL);
CREATE TABLE aliases(phrase TEXT NOT NULL, document TEXT NOT NULL, number TEXT NOT NULL, place INTEGER NOT NULL);
CREATE INDEX aliases_phrase ON aliases(phrase);
CREATE TABLE synonyms(word TEXT NOT NULL, means TEXT NOT NULL);
CREATE TABLE phrases(id INTEGER PRIMARY KEY, said TEXT NOT NULL);
CREATE TABLE words(word TEXT PRIMARY KEY, stem TEXT NOT NULL, uses INTEGER NOT NULL) WITHOUT ROWID;
CREATE VIRTUAL TABLE sections_fts USING fts5(number, title, context, aliases, body,
  content='', contentless_delete=1, tokenize='porter unicode61 remove_diacritics 2');
"""
JUSTICE_LICENCE = "Contains information licensed under the Open Government Licence - Canada."
TC_LICENCE = "Transport Canada material, copied for free, non-commercial use with credit to the source."
# Rows a pilot never searches for. They stay readable inside their document.
QUIET = re.compile(r"^(?:table of contents|document history|information management|contact(?: us| office)?|description of changes|"
                   r"cancelled documents|foreword|related provision.*)\W*$", re.I)


def plain(body):
    """Words only, for the search index."""
    body = re.sub(r"\[\[figure:[^|\]]*\|([^\]]*)\]\]|\[\[note:([^\]]*)\]\]", lambda m: " " + (m[1] or m[2] or "") + " ", body)
    body = re.sub(r"</t[dh]>|</tr>", " ", body)
    body = re.sub(r"<[^>]+>", "", body)
    return body.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def xml_path(folder, url):
    return folder / (url.split("laws-lois.justice.gc.ca/")[1].replace("/index.html", "") + ".xml")


def stemmer(words):
    """The stem SQLite's own porter tokenizer gives each word, so the app never disagrees with the index."""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE t USING fts5(w, tokenize='porter unicode61 remove_diacritics 2')")
    words = sorted(words)
    db.executemany("INSERT INTO t(rowid,w) VALUES(?,?)", enumerate(words))
    db.execute("CREATE VIRTUAL TABLE v USING fts5vocab(t, instance)")
    return {words[doc]: term for term, doc in db.execute("SELECT term,doc FROM v WHERE offset=0")}


def indexed(db, search):
    """What the search index holds for each entry: id, number, title, context, pilots' words, text, and the phrases alone."""
    aliases, opened, phrases = {}, set(), dict(search["phrases"])
    for phrase, targets in search["aliases"]:
        for target in targets:
            aliases.setdefault(tuple(target), []).append(phrase)
    for id_, code, kind, number, title, context, status, body, doc_title, doc_status in db.execute("""
          SELECT s.id,d.code,s.kind,s.number,s.title,s.context,s.status,s.body,d.title,d.status FROM sections s JOIN documents d ON d.id=s.document_id""").fetchall():
        words = plain(body)
        if status or doc_status or QUIET.match(title) or (not words.strip() and kind == "heading"):
            continue
        said = aliases.get((code, number), []) if number else []
        if code not in opened:
            # Words for a whole document belong to its first page.
            opened.add(code)
            said = said + aliases.get((code, ""), [])
        asked = phrases.pop((code, number), []) if number else []
        if not number and (code, "") in phrases:
            asked = phrases.pop((code, ""))
        yield id_, number, title, f"{doc_title} {context}", " | ".join(said + asked), words, asked


def tally(db, search):
    """In how many indexed entries each word stands."""
    counts = {}
    for _, _, title, _, said, words, _ in indexed(db, search):
        for word in set(re.findall(r"[a-z]{4,}", f"{title} {words} {said}".lower())):
            counts[word] = counts.get(word, 0) + 1
    return counts


class Build:
    def __init__(self, out, previous, shipped=None):
        out.unlink(missing_ok=True)
        self.db = sqlite3.connect(out)
        self.db.executescript(SCHEMA)
        self.old = sqlite3.connect(previous.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        self.current = self.old.execute("SELECT count(*) FROM pragma_table_info('sections') WHERE name='key'").fetchone()[0] > 0
        self.keys = dict(self.old.execute("SELECT key,id FROM sections")) if self.current else {}
        self.next_id = 1 + max(self.old.execute("SELECT max(id) FROM sections").fetchone()[0], 200000)
        # Entries a pilot may have saved from the library now in the app keep their id.
        self.shipped, self.taken = {}, set()
        if shipped:
            now = sqlite3.connect(shipped.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
            for id_, key, document, title, body in now.execute("SELECT id,key,document_id,title,body FROM sections"):
                self.shipped[key] = id_
                self.shipped.setdefault((document, title.lower(), body), id_)
            self.next_id = max(self.next_id, 1 + now.execute("SELECT max(id) FROM sections").fetchone()[0])
        self.codes = {}
        for (code,) in self.old.execute("SELECT code FROM documents"):
            code = tidy.CODES.get(code, code)
            self.codes[code] = self.codes.get(code, 0) + 1
        self.slugs = set()

    def old_ids(self, document_id):
        """Numbered entries keep their id, so links and saved rules keep working."""
        found = {}
        for id_, number in self.old.execute("SELECT id,number FROM sections WHERE document_id=? AND number<>'' ORDER BY sort_order", (document_id,)):
            found.setdefault(number, []).append(id_)
        return {number: ids[0] for number, ids in found.items() if len(ids) == 1}

    def document(self, row, entries, extra):
        id_, code, title, category, source_name, url, order = row
        ids, numbers = self.old_ids(id_), {}
        for e in entries:
            if e["number"]:
                numbers[e["number"]] = numbers.get(e["number"], 0) + 1
        prefix = [code] if self.codes.get(code, 1) == 1 else [code, "@source:" + url]
        slug = re.sub(r"[^a-z0-9]+", "-", (code if self.codes.get(code, 1) == 1 else url.rstrip("/").split("/")[-1]).lower()).strip("-")
        if slug in self.slugs:
            slug += f"-{id_}"
        self.slugs.add(slug)
        keys, rows, seen, paths = [], [], {}, []
        for index, e in enumerate(entries):
            unique = e["number"] and numbers[e["number"]] == 1
            parent = e["parent"]
            segment = e["number"] or "@heading:" + (e["title"] or "Untitled")
            path = (paths[parent] if parent is not None else []) + [segment]
            paths.append(path)
            key = json.dumps(prefix + ([e["number"]] if unique else path), ensure_ascii=False, separators=(",", ":"))
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = json.dumps(prefix + path + [f"@copy:{seen[key]}"], ensure_ascii=False, separators=(",", ":"))
            sid = self.keys.get(key) if self.current else self.shipped.get(key) or self.shipped.get((id_, e["title"].lower(), e["body"])) or (ids.get(e["number"]) if unique else None)
            if sid in self.taken:
                sid = None
            if sid is None:
                sid, self.next_id = self.next_id, self.next_id + 1
            self.taken.add(sid)
            e["id"], e["key"] = sid, key
            crumbs, up = [], parent
            while up is not None:
                p = entries[up]
                crumbs.insert(0, " — ".join(x for x in (p["number"], p["title"]) if x) if p["number"].upper().startswith("PART") else
                              " ".join(x for x in (p["number"], p["title"]) if x))
                up = p["parent"]
            e["context"] = " › ".join(crumbs)
            rows.append((sid, id_, entries[parent]["id"] if parent is not None else None, key, e["kind"], e["number"], e["title"],
                         e["context"], e["status"], e["body"], e["history"], e["inforce"], len(path), index + 1))
        digest = hashlib.sha256(json.dumps([r[3:] for r in rows], ensure_ascii=False).encode()).hexdigest()
        self.db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            id_, slug, "TC", code, title, category, extra.get("status", ""), source_name, url, extra["current_to"],
            extra.get("last_amended", ""), extra["retrieved_at"], extra["licence"], order, digest))
        self.db.executemany(f"INSERT INTO sections VALUES({','.join('?' * 14)})", rows)
        for e in entries:
            self.db.executemany("INSERT INTO definitions VALUES(?,?,?)", [(t, e["id"], b) for t, b in e["definitions"]])

    def laws(self, folder, today):
        for row in json.loads((HERE / "laws.json").read_text()):
            id_, code, title, category, url, order = row
            law = justice.read(xml_path(folder, url), code)
            self.document((id_, code, title, category, "Justice Canada", url, order), law["entries"], {
                "current_to": law["meta"]["current_to"], "last_amended": law["meta"]["last_amended"],
                "retrieved_at": today, "licence": JUSTICE_LICENCE})

    def copied(self):
        """A library already in this shape: Transport Canada's documents come over as they are."""
        for table, where in (("documents", "source_name<>'Justice Canada'"), ("sections", "document_id IN (SELECT id FROM documents WHERE source_name<>'Justice Canada')"),
                             ("definitions", "section_id IN (SELECT s.id FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.source_name<>'Justice Canada')"), ("changes", "1")):
            for row in self.old.execute(f"SELECT * FROM {table} WHERE {where}"):
                self.db.execute(f"INSERT INTO {table} VALUES({','.join('?' * len(row))})", row)
        # A library without Transport Canada's text (scripts/updates/slim.py) brings that text's word counts instead.
        if self.old.execute("SELECT 1 FROM sqlite_master WHERE name='words_elsewhere'").fetchone():
            self.db.execute("CREATE TABLE words_elsewhere(word TEXT PRIMARY KEY, uses INTEGER NOT NULL)")
            self.db.executemany("INSERT INTO words_elsewhere VALUES(?,?)", self.old.execute("SELECT * FROM words_elsewhere"))

    def changes(self):
        """What a pilot should notice: the old text of each rule that changed since the previous library."""
        seed = json.loads((HERE / "changes.json").read_text())
        if self.current:
            rows = self.db.execute("""SELECT s.id,s.number,s.body,s.status,d.id,d.last_amended,s.history FROM sections s JOIN documents d ON d.id=s.document_id
                                      WHERE d.source_name='Justice Canada' AND s.number<>'' AND s.kind='section'""").fetchall()
            for id_, number, body, status, document, date, history in rows:
                before = self.old.execute("SELECT body,status FROM sections WHERE document_id=? AND number=? AND kind='section'", (document, number)).fetchall()
                if len(before) == 1 and before[0] == (body, status) or len(before) > 1:
                    continue
                kind = "new" if not before or before[0][1] else "repealed" if status else "changed"
                self.change(date, id_, kind, history.split(";")[-1].strip(), before[0][0] if before and kind != "new" else "")
        else:
            for number in seed["rules"]:
                id_ = self.db.execute("SELECT s.id FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.code=? AND number=?", (seed["document"], number)).fetchone()[0]
                before = self.old.execute("SELECT body FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.code=? AND number=?", (seed["document"], number)).fetchone()
                self.change(seed["date"], id_, "changed" if before else "new", seed["by"], before[0].strip() if before else "")

    def change(self, date, section, kind, by, before):
        self.db.execute("DELETE FROM changes WHERE section_id=? AND date=?", (section, date))
        self.db.execute("INSERT INTO changes(date,section_id,kind,by,before) VALUES(?,?,?,?,?)", (date, section, kind, by, before))

    def carried(self):
        if self.current:
            return self.copied()
        twins = dict(self.db.execute("SELECT number,s.title FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.code='SOR/96-433' AND number<>''"))
        pages, chapters = outline.contents(self.old)
        for row in self.old.execute("""SELECT id,code,title,category,source_name,source_url,sort_order,current_to,retrieved_at FROM documents
              WHERE source_name NOT LIKE 'Justice%' AND category<>'TC AIM' AND code NOT LIKE 'HOT%' ORDER BY sort_order,id""").fetchall():
            entries, facts = tidy.document(self.old, row, twins)
            if not entries:
                continue
            entries = outline.mend(entries, facts, row[0], row[1], pages, chapters)
            if row[3] == "Standards":
                for e in entries:
                    # "[Burners": brackets around amended text, cut in two by the heading.
                    if e["title"].count("[") != e["title"].count("]"):
                        e["title"] = e["title"].strip("[] ").strip() if e["title"].strip("[] ").count("[") == e["title"].strip("[] ").count("]") else e["title"]
                    e["definitions"] = meanings.meanings_of(e["title"], e["body"])
            self.document((row[0], facts["code"], facts["title"], row[3], "Transport Canada", row[5], row[6]), entries, {
                "current_to": facts["date"], "last_amended": facts["amended"], "status": facts["status"],
                "retrieved_at": row[8][:10], "licence": TC_LICENCE})

    def finish(self, version, search):
        db = self.db
        used = {m for (b,) in db.execute("SELECT body FROM sections WHERE body LIKE '%[[figure:%'") for m in re.findall(r"\[\[figure:([a-f0-9]{64})\|", b)}
        for key in sorted(used):
            db.execute("INSERT INTO figures VALUES(?,?,?,?,?,?,?)", self.old.execute("SELECT key,caption,source_url,mime,width,height,data FROM figures WHERE key=?", (key,)).fetchone())
        for phrase, targets in search["aliases"]:
            db.executemany("INSERT INTO aliases VALUES(?,?,?,?)", [(phrase, document, number, order) for order, (document, number) in enumerate(targets)])
        db.executemany("INSERT INTO synonyms VALUES(?,?)", search["synonyms"])
        db.executemany("INSERT INTO links(authority,code,title,detail,url,words) VALUES('TC',?,?,?,?,?)", search["links"])
        counts, spoken = tally(db, search), {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='words_elsewhere'").fetchone():
            for word, uses in db.execute("SELECT word,uses FROM words_elsewhere"):
                counts[word] = counts.get(word, 0) + uses
        for id_, *columns, asked in indexed(db, search):
            if asked:
                spoken[id_] = asked
            db.execute("INSERT INTO sections_fts(rowid,number,title,context,aliases,body) VALUES(?,?,?,?,?,?)", (id_, *columns))
        split = {phrase: re.findall(r"[a-z0-9]+", phrase.lower()) for asked in spoken.values() for phrase in asked}
        stems = stemmer(set(counts) | {w for ws in split.values() for w in ws})
        db.executemany("INSERT INTO words VALUES(?,?,?)", [(w, stems[w], n) for w, n in sorted(counts.items()) if n >= 2])
        db.executemany("INSERT INTO phrases VALUES(?,?)", [(i, "|".join(" ".join(stems[w] for w in split[p]) for p in asked)) for i, asked in spoken.items()])
        db.execute("INSERT INTO sections_fts(sections_fts) VALUES('optimize')")
        for key, value in {"data_version": version, "schema_version": "3", "authority": "TC",
                           "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                           "notes": "Unofficial copy. Each document names its publisher and date."}.items():
            db.execute("INSERT INTO meta VALUES(?,?)", (key, value))
        db.commit()
        db.execute("VACUUM")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("The new database failed SQLite's own check.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xml", type=pathlib.Path, required=True)
    parser.add_argument("--previous", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--shipped", type=pathlib.Path, help="the library now in the app, when --previous is an older one: its entries keep their ids")
    args = parser.parse_args()
    if args.out.resolve() == args.previous.resolve():
        raise SystemExit("Build to a new file; the previous library is an input.")
    import searchwords
    build = Build(args.out, args.previous, args.shipped)
    build.laws(args.xml, datetime.date.today().isoformat())
    build.carried()
    build.changes()
    build.finish(args.version, searchwords.load())
    print(args.out, args.out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
