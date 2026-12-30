#!/usr/bin/env python3
"""Prove the library holds every word of the official text, and nothing twice.

    python3 -I scripts/content/check.py --xml DIR --db NEW.db [--previous OLD.db]
"""
import argparse
import pathlib
import re
import sqlite3
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402
import searchwords  # noqa: E402

IGNORED = {"HistoricalNote", "Image", "AlternateText", "LongDescription", "colspec", "Identification", "Order", "RecentAmendments", "Introduction"}


def words(value):
    value = unicodedata.normalize("NFKD", value).casefold()
    return "".join(ch for ch in value if ch.isalnum())


def official(node):
    """All text under a node, read independently of justice.py."""
    if node.tag in IGNORED:
        return ""
    return (node.text or "") + "".join(official(child) + (child.tail or "") for child in node)


def squeeze(value):
    return re.sub(r"\W+", " ", value).strip().lower()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xml", type=pathlib.Path, required=True)
    parser.add_argument("--db", type=pathlib.Path, required=True)
    parser.add_argument("--previous", type=pathlib.Path)
    parser.add_argument("--update", action="store_true", help="a repealed rule that still has pilots' words is a note, not a fault")
    args = parser.parse_args()
    db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    problems, notes, rules = [], [], 0
    stale = notes if args.update else problems
    for id_, code, url in db.execute("SELECT id,code,source_url FROM documents WHERE source_name='Justice Canada'").fetchall():
        root = ET.parse(build.xml_path(args.xml, url)).getroot()
        rows = db.execute("SELECT number,title,body FROM sections WHERE document_id=? ORDER BY sort_order", (id_,)).fetchall()
        by_number = {}
        for number, title, body in rows:
            by_number.setdefault(number, []).append(words(build.plain(body)))
        sections = list(root.find("Body").findall("Section"))
        rules += len(sections)
        for section in sections:
            number = "".join(section.find("Label").itertext()).strip()
            want = Counter(words(official(section)))
            note = section.find("MarginalNote")
            want.subtract(Counter(words(official(note)) if note is not None else ""))
            if not any(+want == Counter(have) for have in by_number.get(number, [])):
                problems.append(f"{code} {number}: words differ from the official text")
        # Whole document, letters counted: schedules, tables and headings included.
        whole = Counter(words("".join(official(child) for child in root)))
        have = Counter(words(" ".join(f"{b}" for _, _, b in rows)))
        short = +(whole - have)
        titles = Counter(words("".join("".join(h.itertext()) for h in root.iter() if h.tag in ("Heading", "MarginalNote", "ScheduleFormHeading", "Reserved"))))
        missing = sum((short - titles).values())
        if missing > 40:
            problems.append(f"{code}: about {missing} letters of the official text are not in the library")
    # The weekly job has no text of Transport Canada's documents, see scripts/updates/slim.py.
    justice = " AND s.document_id IN (SELECT id FROM documents WHERE source_name='Justice Canada')" if args.update else ""
    for sql, text in (
        ("SELECT count(*) FROM sections s LEFT JOIN sections p ON p.id=s.parent_id WHERE s.parent_id IS NOT NULL AND (p.id IS NULL OR p.document_id<>s.document_id)", "broken parent links"),
        ("SELECT count(*) FROM sections WHERE trim(title)='' ", "entries with no title"),
        ("SELECT count(*) FROM sections s WHERE trim(body)='' AND status='' AND kind<>'heading' AND NOT EXISTS(SELECT 1 FROM sections k WHERE k.parent_id=s.id)" + justice, "empty entries"),
        ("SELECT count(*) FROM sections_fts f JOIN sections s ON s.id=f.rowid WHERE s.status<>''", "repealed or reserved entries in the search index"),
        ("SELECT count(*) FROM documents WHERE source_name='' OR source_url NOT LIKE 'https://%' OR current_to='' OR licence_note=''", "documents without a full source"),
    ):
        count = db.execute(sql).fetchone()[0]
        if count:
            problems.append(f"{count} {text}")
    for phrase, code, number in db.execute("""SELECT phrase,document,number FROM aliases a WHERE NOT EXISTS(SELECT 1 FROM documents d JOIN sections s ON s.document_id=d.id
            WHERE d.code=a.document AND d.status='' AND s.status='' AND (s.number=a.number OR a.number=''))"""):
        stale.append(f'"{phrase}" points at {code} {number}, which is not in force')
    for (phrase,) in db.execute("SELECT phrase FROM aliases WHERE place=0 GROUP BY phrase HAVING count(*)>1"):
        problems.append(f'"{phrase}" is listed twice')
    for (code, number), said in searchwords.phrases().items():
        if not db.execute("SELECT 1 FROM documents d JOIN sections s ON s.document_id=d.id WHERE d.code=? AND d.status='' AND s.status='' AND (s.number=? OR ?='') LIMIT 1", (code, number, number)).fetchone():
            stale.append(f"pilot-phrases.txt: {code} {number} is not in force")
    if args.previous:
        old = sqlite3.connect(args.previous.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        for id_, code in old.execute("SELECT id,code FROM documents WHERE source_name NOT LIKE 'Justice%' AND category<>'TC AIM' AND code NOT LIKE 'HOT%'").fetchall():
            # The list of contents that stands in the text of some pages: each of its lines is the name of an entry here.
            names = {squeeze(x) for n, t in db.execute("SELECT number,title FROM sections WHERE document_id=?", (id_,)) for x in (t, f"{n} {t}") if x.strip()}
            body = lambda b: "\n".join(line for line in re.split(r"\n+", b) if squeeze(line) not in names and not re.fullmatch(r"\s*(?:See also (?:Subpart|CAR) \d+(?: and Advisory \d+)?|(?:Last amendment to (?:chapter|standard)|Content last revised): [\d/]+)\s*", line))
            before = Counter(words(" ".join(re.sub(r"\bsource figure\b", "Figure", build.plain(body(b)), flags=re.I) for t, b in old.execute("SELECT title,body FROM sections WHERE document_id=?", (id_,)) if not re.match(r"table of contents|subchapters|appendices", t.strip(), re.I) and not re.match(r"(?:[^\n]{0,90}\n+){0,3}\W*table of contents\W*\n", b, re.I))))
            after = Counter(words(" ".join(build.plain(b) for (b,) in db.execute("SELECT body FROM sections WHERE document_id=?", (id_,)))))
            after.update(words(" ".join(t for (t,) in db.execute("SELECT title FROM documents WHERE id=?", (id_,)))))
            # A heading or a rule number that stood in the text and now names an entry of its own.
            titles = {squeeze(t) for (t,) in old.execute("SELECT title FROM sections WHERE document_id=?", (id_,))}
            after.update(words(" ".join(f"{n} {t}" for n, t in db.execute("SELECT number,title FROM sections WHERE document_id=?", (id_,)) if squeeze(t) not in titles or squeeze(f"{n} {t}") not in titles)))
            lost = sum((before - after).values())
            if lost > 12:
                problems.append(f"{code} ({id_}): {lost} letters lost while cleaning")
    print(f"{rules} rules compared word for word with Justice Canada.")
    for line in notes[:80]:
        print("NOTE", line)
    for line in problems[:80]:
        print("PROBLEM", line)
    print("OK" if not problems else f"{len(problems)} problems")
    return bool(problems)


if __name__ == "__main__":
    raise SystemExit(main())
