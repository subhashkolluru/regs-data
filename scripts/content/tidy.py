"""Clean the carried Transport Canada documents. Spacing, headings and labels only; no word of the text changes."""
import html
import json
import re

DATE = re.compile(r"(\d{4})[-/.](\d{2})[-/.](\d{2})")
DROP = re.compile(r"^(?:table of contents|subchapters|appendices)\W*$", re.I)
NUMBER = re.compile(r"^((?:\d{3,4}\.\d+(?:\.\d+)*)|(?:\d{1,2}(?:\.\d+)+))\s*[.)–—-]?\s+(.+)$")
LABEL = re.compile(r"^(\(\d+(?:\.\d+)?\)|\d+\))\s*(.+)$", re.S)


CODES = {"SD Alert": "Service Difficulty Alert", "SD Advisory": "Service Difficulty Advisory"}


def spaces(value):
    return re.sub(r"[ \t\u00a0\u2009\u200b\u00ad]+", " ", value).strip()


def body(value, known):
    """Collapse layout whitespace, keep paragraphs, and mark pictures this app does not hold."""
    value = html.unescape(value) if "<table" not in value else re.sub(r"&nbsp;|&#160;", " ", value)
    out = []
    for part in re.split(r"(<table>.*?</table>)", value.replace("\r", ""), flags=re.S):
        if part.startswith("<table>"):
            part = re.sub(r"\s*\n\s*", " ", part)
            part = re.sub(r"[ \t\u00a0]+", " ", part)
            if re.sub(r"<[^>]+>", "", part).strip():
                out.append(part)
            continue
        for line in part.split("\n"):
            line = spaces(line)
            if not line:
                continue
            figure = re.match(r"\[\[figure:([^|\]]*)\|([^\]]*)\]\]$", line)
            if figure:
                caption = figure[2] if not re.fullmatch(r"(?:source figure|image|figure|logo)?", figure[2].strip(), re.I) else "Figure"
                line = f"[[figure:{figure[1] if figure[1] in known else 'official'}|{caption}]]"
            out.append(line)
    return "\n\n".join(out)


def tidy_title(title):
    title = spaces(html.unescape(title))
    title = re.sub(r"\s+[-–—]\s+(?:Canadian Aviation Regulations \(CARs?\)|Civil Aviation Safety Alerts? \(CASA\).*|Service Difficulty (?:Alert|Advisory))\s*$", "", title, flags=re.I)
    return title.strip(" -–—")


RESERVED = re.compile(r"\W*(?:\(\d+\)\s*)?reserved\W*", re.I)
WEAK = re.compile(r"^(?:(?:aeroplanes?|helicopters?|gliders?|balloons?|class \d|rating| |-|,)*requirements?|period of validity)$", re.I)
FRONT = ("introduction", "foreword", "preamble")


def settle(entries, facts, twins):
    """Undo nesting under a foreword, mark reserved rows, and say what a bare "Requirements" is for."""
    for e in entries:
        while e["parent"] is not None and not entries[e["parent"]]["number"] and entries[e["parent"]]["title"].lower() in FRONT:
            e["parent"] = entries[e["parent"]]["parent"]
        if RESERVED.fullmatch(e["body"]) or (not e["body"] and RESERVED.fullmatch(e["title"])):
            e["status"] = "reserved"
        twin = twins.get(re.sub(r"^(\d)2", r"\g<1>0", e["number"])) if facts["code"].startswith("Std ") else None
        if twin and WEAK.match(e["title"]):
            home = twin.split(": ")[0]
            if home.lower() not in e["title"].lower():
                e["title"] = f"{home}: {e['title']}"
        if re.fullmatch(r"to \d+\.\d+ reserved", e["title"], re.I):
            e["number"], e["title"], e["status"], e["body"] = f"{e['number']} {e['title'][:-9]}", "Reserved", "reserved", ""
    divisions = [i for i, e in enumerate(entries) if re.match(r"division\b", e["title"], re.I)]
    if len(divisions) == 1:
        # One lone division heading in the page: the numbered rules after it don't belong to it.
        first = next((i for i, e in enumerate(entries) if e["parent"] == divisions[0]), None)
        for i, e in enumerate(entries):
            if e["parent"] == divisions[0] and i != first and re.match(r"\d{3,4}\.\d+$", e["number"]):
                e["parent"] = None
    if re.match(r"(?:advisory circular|commercial and business)", facts["title"], re.I):
        subject = re.search(r"Subject:\s*</th>\s*<td>(.+?)</td>", entries[0]["body"]) if entries else None
        named = [e["title"] for e in entries[:2] if not re.match(r"introduction|commercial and business|about|cancellation|purpose", e["title"], re.I)]
        notice = re.search(r"\d{4}-\d{2}-\d{2}(?:, RDIMS \d+)?\s*[–-]\s*(.+?)(?:\n|$)", entries[0]["body"]) if entries and entries[0]["title"].lower().startswith("cancellation") else None
        name = subject[1] if subject else notice[1] if notice else named[0] if named else ""
        if name:
            facts["title"] = re.sub(r"\s+is cancelled\b.*$", "", spaces(name))
    return entries, facts


def document(old, row, twins):
    id_, code, title, category, _, url, _, current_to, _ = row
    known = {r[0] for r in old.execute("SELECT key FROM figures")} if not hasattr(document, "known") else document.known
    document.known = known
    rows = old.execute("SELECT id,parent_id,number,title,body,level FROM sections WHERE document_id=? ORDER BY sort_order,id", (id_,)).fetchall()
    text = "\n".join(f"{r[3]}\n{r[4]}" for r in rows[:4])
    cancelled = any(re.match(r"cancellation notice", r[3], re.I) for r in rows[:4]) or bool(re.search(r"\bis (?:hereby )?cancel(?:led|ed)\b", text[:900]))
    currency = old.execute("SELECT page_modified,publisher_amendment_dates FROM document_currency WHERE document_id=?", (id_,)).fetchone() or ("", "[]")
    amended = max([d for d in json.loads(currency[1] or "[]")] or [""])
    date = DATE.search(current_to or "")
    facts = {
        "code": CODES.get(code, code),
        "title": tidy_title(title), "status": "cancelled" if cancelled else "",
        "date": "-".join(date.groups()) if date else (currency[0] or ""), "amended": amended,
    }
    lead = re.search(r"cancellation notice\s*(?:[^\n]*?\d{4}-\d{2}-\d{2})?\W*[-–—,]?\s*(.+?)\s*(?:,?\s*\(RDIMS|,? is (?:hereby )?cancel|,? has been)", text, re.I | re.S)
    if cancelled and lead and re.match(r"(?:advisory circular|commercial and business)", facts["title"], re.I):
        name = spaces(re.sub(r"\s+", " ", lead[1])).strip(" ,-–—")
        if 8 < len(name) < 140 and "RDIMS" not in name:
            facts["title"] = name
    entries, index = [], {}
    for sid, parent, number, heading, text, _ in rows:
        heading, text = spaces(html.unescape(heading)), body(text, known)
        generic = re.match(r"(?:advisory circular|commercial and business)", facts["title"], re.I)
        if generic and not entries and re.match(r"<table>", text) and "Issuing Office" in text[:400] and not re.match(r"subject|cancel", heading, re.I):
            heading = "Subject: " + heading
        subject = re.match(r"subject\s*:\s*(.+)$", heading, re.I)
        if subject or (heading.lower() == "subject" and text):
            name = spaces(subject[1] if subject else text.split("\n")[0])
            facts["title"] = name[:1].upper() + name[1:]
            if not subject:
                index[sid] = index.get(parent)
                continue
            heading = "About this circular"
        if DROP.match(heading) or (not text and re.fullmatch(r"reserved|deleted", heading, re.I)):
            index[sid] = index.get(parent)
            continue
        if re.match(r"last amendment to standard", heading, re.I):
            stamp = DATE.search(heading)
            if stamp:
                facts["amended"] = max(facts["amended"], "-".join(stamp.groups()))
            index[sid] = index.get(parent)
            continue
        if not number:
            embedded = NUMBER.match(heading)
            if embedded:
                number, heading = embedded[1], embedded[2]
        if heading.lower().startswith(number.lower() + " ") and number:
            heading = heading[len(number):].strip(" -–—:.")
        above = index.get(parent)
        # "(9) Level B Training" under 723.98 is 723.98(9).
        label = LABEL.match(heading)
        if not number and label and above is not None and re.match(r"\d{3,4}\.\d+", entries[above]["number"]) and "(" not in entries[above]["number"]:
            number, heading = entries[above]["number"] + "(" + label[1].strip("()") + ")", label[2]
        same = not number and tidy_title(heading).lower() in (tidy_title(title).lower(), facts["title"].lower())
        if same and not text:
            index[sid] = above
            continue
        if same:
            heading = "Introduction"
        heading = heading.rstrip(":").strip() or "Introduction"
        if heading.isupper() and len(heading) > 5:
            heading = heading[:1] + heading[1:].lower()
        empty = not text and bool(re.search(r"\breserved\b|\bdeleted\b", heading, re.I))
        if empty:
            heading = "Reserved" if re.search("reserved", heading, re.I) else "Deleted"
        entries.append({"kind": "section" if text else "heading", "parent": above, "level": 0, "number": number, "title": heading,
                        "body": text, "history": "", "inforce": "", "definitions": [], "own_title": True, "status": "reserved" if empty else ""})
        index[sid] = len(entries) - 1
    return settle(entries, facts, twins)
