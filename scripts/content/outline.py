"""Put back what the first copy of Transport Canada's pages lost: headings that have no text of their own.

Every page carries its own table of contents, and the copy kept it. This reads that list and
  - gives a rule its own entry when the copy left it inside its division's text (Standard 426),
  - puts the missing division, subchapter and group headings back, each before the rule it stands above,
  - puts back the numbers a page lists as reserved,
  - hangs each rule under its own division.
What a page has and its table of contents doesn't list is in repairs.json, each with where it was read.
No word of a rule changes here; scripts/content/audit.py compares every word with the copy.
"""
import json
import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
RULE = re.compile(r"^\[?((?:523-VLA|\d{3,4})\s?\.\s?\d+(?:\.\d+)*(?:-\d+)?)\]?(?:\s*(?:to|and|&|[-–])\s*(\d{3,4}\.\d+))?\s*[-–—:.]?\s*(.*)$")
TOP = re.compile(r"^(?:division|subchapter|chapter)\b", re.I)
ELSEWHERE = re.compile(r"^(?:schedule|appendix|annex|standards? not |content last|last amendment|\(|preamble|foreword|introduction|definitions?$|list of figures|"
                       r"information note|airworthiness manual advisory|january|deleted$|amendment foreword|see also|\[\[|the personnel)", re.I)
EMPTY = re.compile(r"\W*(?:reserved|\(?deleted\b.*|repealed)\W*", re.I)
STAMP = re.compile(r"\s*\((?:effective|amended|deleted)[^)]*\)", re.I)


def norm(text):
    return re.sub(r"\W+", " ", STAMP.sub("", text)).lower().strip()


def contents(old):
    """Each page's own table of contents: document id -> list of lines, and for a chapter in several pages, the chapter's."""
    pages, chapters = {}, {}
    for id_, code, text in old.execute("""SELECT d.id,d.code,s.body FROM sections s JOIN documents d ON d.id=s.document_id
          WHERE d.category='Standards' AND s.title LIKE 'Table of content%' ORDER BY d.sort_order,d.id"""):
        lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
        pages.setdefault(id_, [line for line in lines if line])
        if code.startswith("AWM"):
            chapters.setdefault(code, pages[id_])
    # Standard 721 prints its contents inside its introduction.
    for id_, text in old.execute("SELECT s.document_id,s.body FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.code='Std 721' AND s.body LIKE '%Division II - %721.08 - %'"):
        pages.setdefault(id_, [line for line in (re.sub(r"\s+", " ", line).strip() for line in text.split("\n")) if line])
    # Two chapters print their contents as the text of their first page.
    for code in ("AWM 523", "AWM 529"):
        for (text,) in old.execute("SELECT s.body FROM sections s JOIN documents d ON d.id=s.document_id WHERE d.code=? ORDER BY d.sort_order,s.sort_order", (code,)):
            lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n") if line.strip()]
            if sum(bool(RULE.match(line)) for line in lines) > 40:
                chapters[code] = lines
                break
    return pages, chapters


def read(lines, named):
    """The list as (group, [(number, last number, title)]) in page order."""
    groups, top = [{"title": "", "top": "", "rules": [], "empty": False}], ""
    for line in lines:
        rule = RULE.match(line)
        if rule:
            groups[-1]["rules"].append((rule[1].replace(" ", ""), rule[2] or "", rule[3].strip(" .")))
        elif EMPTY.fullmatch(line):
            groups[-1]["empty"] = not groups[-1]["rules"]
        elif not ELSEWHERE.match(line) and len(line) < 160 and (named or TOP.match(line) or line.lower().startswith("subdivision")):
            sub = re.match(r"^subdivision\b", line, re.I) or not TOP.match(line)
            if not sub:
                top = line
            groups.append({"title": line, "top": top if sub and top else "", "rules": [], "empty": bool(re.search(r"\breserved\b|\bdeleted\b", line, re.I))})
    return [g for g in groups if g["title"] or g["rules"]]


def heading(title, number="", status="", body=""):
    return {"kind": "section" if body else "heading", "parent": None, "level": 0, "number": number, "title": title, "body": body, "history": "",
            "inforce": "", "definitions": [], "own_title": True, "status": status}


class Page:
    """The entries with their parents as objects, so rows can be put in and moved without counting."""

    def __init__(self, entries):
        self.rows = entries
        for e in entries:
            e["parent"] = entries[e["parent"]] if e["parent"] is not None else None

    def entries(self):
        place = {id(e): i for i, e in enumerate(self.rows)}
        for e in self.rows:
            e["parent"] = place[id(e["parent"])] if e["parent"] is not None else None
            if e["parent"] is not None and e["parent"] > place[id(e)]:
                raise SystemExit(f"{e['number']} {e['title']}: stands before its own heading")
        return self.rows

    def at(self, row):
        return next(i for i, e in enumerate(self.rows) if e is row)

    def put(self, row, before=None, after=None):
        self.rows.insert(self.at(before) if before else self.at(after) + 1 if after else len(self.rows), row)
        return row

    def numbered(self, number):
        return next((e for e in self.rows if e["number"] == number or e["number"].startswith(number + " ")), None)

    def end(self, row):
        """The last entry inside this one."""
        last = row
        for e in self.rows[self.at(row) + 1:]:
            up = e
            while up is not None and up is not row:
                up = up["parent"]
            if up is None:
                break
            last = e
        return last

    def split(self, row, start, number, title, parent=None):
        """Cut a row's text at a paragraph; the paragraph itself becomes the new row's number and title."""
        parts = row["body"].split("\n\n")
        found = [i for i, p in enumerate(parts) if norm(p) == norm(start) or p.startswith(start)]
        if not found:
            raise SystemExit(f"{row['number']} {row['title']}: no paragraph {start!r}")
        cut = found[0]
        row["body"] = "\n\n".join(parts[:cut])
        row["kind"] = "section" if row["body"] else "heading"
        fresh = heading(title, number, "", "\n\n".join(parts[cut + 1:]))
        fresh["parent"] = parent if parent is not None else row
        return self.put(fresh, after=row)


def restore(page, lines, own_page, groupings_named):
    """Headings, reserved numbers and buried rules, from the page's own table of contents."""
    groups = read(lines, groupings_named)
    listed = [(g, r) for g in groups for r in g["rules"]]
    # A rule the copy left inside its division's text.
    for g, (number, last, title) in listed:
        if not own_page or page.numbered(number) or EMPTY.fullmatch(title):
            continue
        for row in [e for e in page.rows if e["title"] != "Introduction"]:
            line = next((p for p in row["body"].split("\n\n") if re.match(re.escape(number) + r"\s", p) and norm(p) == norm(f"{number} {title}")), None)
            if line:
                page.split(row, line, number, title)
                break
    # Rules split out of one text stand as siblings, in the order of the page.
    for g, (number, *_) in listed:
        row = page.numbered(number)
        if row and row["parent"] is not None and row["parent"]["number"] and not number.startswith(row["parent"]["number"]):
            row["parent"] = row["parent"]["parent"]
    present = {number: row for _, (number, *_) in listed if (row := page.numbered(number))}
    made, tops = {}, [g for g in groups if TOP.match(g["title"]) and any(n in present for h in groups if h is g or h["top"] == g["title"] for n, *_ in h["rules"])]
    known = {norm(e["title"]): e for e in page.rows if not e["number"]}
    for index, g in enumerate(groups):
        inside = [present[n] for n, *_ in g["rules"] if n in present]
        nested = [present[n] for h in groups if h["top"] and h["top"] == g["title"] for n, *_ in h["rules"] if n in present]
        after = [present[n] for h in groups[index + 1:] for n, *_ in h["rules"] if n in present]
        first = min(inside + nested, key=page.at, default=None)
        if not g["title"] or (first is None and not (own_page and g["empty"] and after)):
            continue
        if not own_page and TOP.match(g["title"]) and len(tops) == 1:
            continue  # the page is that subchapter; its title says so
        row = known.get(norm(g["title"]))
        if row is None:
            row = heading(g["title"], status="reserved" if g["empty"] and first is None else "")
            page.put(row, before=first or min(after, key=page.at))
        row["parent"] = made.get(g["top"])
        made[g["title"]] = row
        for e in inside:
            e["parent"] = row
    # An entry without a number, between two rules of one group, belongs to that group.
    groupings, current = {id(r) for r in made.values()}, None
    for i, e in enumerate(page.rows):
        if id(e) in groupings:
            current = e
        elif current is not None and not any(e is r for r in present.values()) and (e["parent"] is None or id(e["parent"]) in groupings):
            later = next((r for r in page.rows[i + 1:] if any(r is p for p in present.values()) or id(r) in groupings), None)
            if e["parent"] is not None or norm(e["title"]) in ("definitions", "interpretation") or (later is not None and later["parent"] is current):
                e["parent"] = current
    # Numbers the page keeps free.
    for g in groups:
        for place, (number, last, title) in enumerate(g["rules"]):
            row = page.numbered(number)
            if row is not None and last and row["status"] == "reserved" and " to " not in row["number"]:
                row["number"] = f"{number} to {last}"
            if row is not None or not own_page or not EMPTY.fullmatch(title):
                continue
            before = next((page.numbered(n) for n, *_ in g["rules"][:place][::-1] if page.numbered(n)), made.get(g["title"]))
            if before is not None:
                fresh = heading("Reserved" if "reserved" in title.lower() else "Deleted", f"{number} to {last}" if last else number, "reserved")
                fresh["parent"] = made.get(g["title"])
                page.put(fresh, after=page.end(before) if before["number"] else before)


def find(page, name):
    """An entry by its number, or by its title. "#2" takes the second one, "next X" the entry after X, "until X" the one before it."""
    if name == "end":
        return page.rows[-1]
    word = re.match(r"(next|until) ", name)
    name = name[word.end():] if word else name
    title, _, which = name.partition("#")
    rows = [e for e in page.rows if e["number"] == title] or [e for e in page.rows if norm(e["title"]) == norm(title)]
    if len(rows) < int(which or 1) or (len(rows) > 1 and not which):
        raise SystemExit(f"repairs.json: {name!r} stands for {len(rows)} entries")
    row = rows[int(which) - 1 if which else 0]
    return row if not word else page.rows[page.at(row) + (1 if word[1] == "next" else -1)]


def repair(page, fixes):
    """The short list of faults a table of contents can't show, read on the page itself."""
    for fix in fixes:
        if "put" in fix:
            # A heading before a row; the rows from "holds" up to its end hang under it.
            before = find(page, fix["before"]) if "before" in fix else None
            row = heading(fix["put"], fix.get("number", ""), fix.get("status", ""), fix.get("text", ""))
            ends = [find(page, name) for name in fix.get("holds", [])]
            page.put(row, before=before, after=page.end(find(page, fix["after"])) if before is None else None)
            row["parent"] = find(page, fix["under"]) if fix.get("under") else before["parent"] if before and "under" not in fix else None
            if "holds" in fix:
                rows = page.rows[page.at(ends[0]):page.at(ends[1]) + 1]
                for e in rows:
                    if e["parent"] is None or not any(e["parent"] is r for r in rows):
                        e["parent"] = row
        elif "cut" in fix:
            # Text that stands at the end of the wrong entry: into an entry of its own, or back to its rule.
            row = find(page, fix["cut"])
            fresh = page.split(row, fix["at"], fix.get("number", ""), fix.get("title", ""), row["parent"])
            if "join" in fix:
                page.rows.remove(fresh)
                home = find(page, fix["join"])
                home["body"] = "\n\n".join([home["body"], fix["at"], fresh["body"]])
        elif "from" in fix:
            # A rule with its number at the start of its first paragraph, in the middle of another entry.
            row = find(page, fix["from"])
            parts = row["body"].split("\n\n")
            at = next(i for i, p in enumerate(parts) if p.startswith(fix["number"] + " "))
            parts[at] = parts[at][len(fix["number"]):].strip()
            if "title" in fix:
                fresh = heading(fix["title"], fix["number"], "", "\n\n".join(parts[at:]))
                fresh["parent"] = row["parent"]
                row["body"] = "\n\n".join(parts[:at])
                page.put(fresh, after=row)
            else:
                row["number"], row["body"] = fix["number"], "\n\n".join(parts)
        elif "back" in fix:
            # Text that stands in an entry of its own, though it goes on with the rule before it.
            row, home = find(page, fix["back"]), find(page, fix["into"])
            home["body"] = "\n\n".join([home["body"], f"[[note:{row['title']}]]", row["body"]])
            page.rows.remove(row)
        elif "rules" in fix:
            # Every rule inside one text gets its own entry, in the order of the text.
            row = find(page, fix["rules"])
            parts, after = row["body"].split("\n\n"), row
            starts = [i for i, p in enumerate(parts) if len(p) < 200 and p[-1:] not in ".;" and (m := RULE.match(p)) and m[3][:1].isupper()]
            row["body"] = "\n\n".join(parts[:starts[0]])
            for i, end in zip(starts, starts[1:] + [len(parts)]):
                rule = RULE.match(parts[i])
                fresh = heading(rule[3], f"{rule[1]} to {rule[2]}" if rule[2] else rule[1], "reserved" if EMPTY.fullmatch(rule[3]) else "", "\n\n".join(parts[i + 1:end]))
                fresh["parent"] = row
                after = page.put(fresh, after=after)
        elif "row" in fix:
            row = find(page, fix["row"])
            if "after" in fix:
                page.rows.remove(row)
                page.put(row, after=find(page, fix["after"]))
            for e in page.rows[page.at(find(page, fix["holds"][0])):page.at(find(page, fix["holds"][1])) + 1] if "holds" in fix else []:
                e["parent"] = row
            if "under" in fix:
                row["parent"] = find(page, fix["under"]) if fix["under"] else None
            for field in ("title", "number", "body", "status"):
                if field in fix:
                    row[field] = fix[field]


def join(page, lines):
    """"525.117 Climb" with one line "General" under it is the rule "525.117 Climb: General"."""
    titles = {rule[1]: rule[3] for rule in map(RULE.match, lines) if rule}
    for row in list(page.rows):
        inside = [e for e in page.rows if e["parent"] is row]
        if len(inside) == 1 and row["number"] in titles and not row["body"] and not inside[0]["number"] and norm(titles[row["number"]]) == norm(f"{row['title']} {inside[0]['title']}"):
            row.update(title=titles[row["number"]].strip("[]"), body=inside[0]["body"], kind="section")
            for e in page.rows:
                if e["parent"] is inside[0]:
                    e["parent"] = row
            page.rows.remove(inside[0])


def lift(page, code):
    """"1020.03 (1) Eligible Fuel ..." under a heading without a number: the number belongs to the heading."""
    family = re.search(r"\d{3,4}", code)
    for e in page.rows:
        found = family and not e["number"] and re.match(rf"({family[0]}\.\d+)\s+(?=\(1\)|[A-Z][a-z]+ [a-z])", e["body"])
        if found and ("(1)" in e["body"][:12] or len(e["body"].split("\n\n")[0]) > 60):
            e["number"], e["body"] = found[1], e["body"][found.end():]


def mend(entries, facts, id_, code, pages, chapters):
    page = Page(entries)
    lines = pages.get(id_) or chapters.get(code)
    if id_ not in pages:
        lift(page, code)
    if lines:
        join(page, lines)
        restore(page, lines, id_ in pages, code.startswith("AWM"))
    fixes = json.loads((HERE / "repairs.json").read_text()).get(str(id_), {})
    repair(page, fixes.get("fixes", []))
    facts["title"] = fixes.get("title", facts["title"])
    return page.entries()
