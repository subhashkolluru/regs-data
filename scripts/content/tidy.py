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


RESERVED = re.compile(r"\W*(?:\(\d+\)\s*)?(?:reserved|deleted)\W*", re.I)
STAMPS = re.compile(r"[(\[](?:effective|amended|deleted|change)?[^)\]]*\d{4}/\d{2}/\d{2}[^)\]]*[)\]]", re.I)
WEAK = re.compile(r"^(?:(?:aeroplanes?|helicopters?|gliders?|balloons?|class \d|rating| |-|,)*requirements?|period of validity)$", re.I)
FRONT = ("introduction", "foreword", "preamble")


def settle(entries, facts, twins):
    """Undo nesting under a foreword, mark reserved rows, and say what a bare "Requirements" is for."""
    for e in entries:
        while e["parent"] is not None and not entries[e["parent"]]["number"] and entries[e["parent"]]["title"].lower() in FRONT:
            e["parent"] = entries[e["parent"]]["parent"]
        if RESERVED.fullmatch(e["body"]) or (RESERVED.fullmatch(STAMPS.sub("", e["title"])) and not STAMPS.sub("", e["body"]).strip()):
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


SEE_ALSO = re.compile(r"(?:\s*(?:Preamble|See also (?:Subpart|CAR) \d+(?: and Advisory \d+)?|(?:Last amendment to (?:chapter|standard)|Content last revised): [\d/]+|\((?:effective|amended) [\d/]+\)))+\s*")
NAMES = ("Transport Canada", "Canada Flight Supplement", "Canadian Aviation Regulations", "Civil Aviation", "Air Transport Association", "TC AIM", "CASA", "Canada", "Canadian", "Form One", "Minister", "Supreme Court of Canada", "NAV CANADA")
_short = {}


def short_forms(old):
    """The abbreviations of the library: words that its texts write in capitals ("PCN", "RVOP")."""
    if not _short:
        seen = {}
        for (body,) in old.execute("SELECT body FROM sections WHERE document_id IN (SELECT id FROM documents WHERE source_name NOT LIKE 'Justice%')"):
            for line in body.split("\n"):
                if line.isupper():
                    continue
                for word in re.findall(r"[A-Za-z][A-Za-z\d]+", line):
                    form = seen.setdefault(word.lower(), [0, 0])
                    form[0 if word.isupper() else 1] += 1
        _short.update((w, w.upper()) for w, (up, other) in seen.items() if up > other and w not in ("ins", "map"))
    return _short


def sentence(heading, short):
    """"PHASE II – PCN VALUES IN CANADA" -> "Phase II – PCN values in Canada"."""
    words = re.sub(r"[A-Z][A-Z\d]+", lambda m: short.get(m[0].lower(), m[0].lower()), heading)
    words = re.sub(r"(?<=[’'])[SD]\b", lambda m: m[0].lower(), re.sub(r"\bA\b", "a", words))
    words = re.sub(r"\b(?:ii|iii|iv|vi|vii|viii|ix|xi|xii)\b", lambda m: m[0].upper(), words)
    words = re.sub(r"\b(appendix|phase|division|part|table|annex|category|class|type|level|schedule|chapter)(\s+)([a-z])(?![\w’'])(?!\s+[a-z]+\s+[a-z])", lambda m: m[1] + m[2] + m[3].upper(), words, flags=re.I)
    words = re.sub(r"\b(chapter)\s+(one|two|three|four|five|six)\b", lambda m: f"Chapter {m[2].capitalize()}", words, flags=re.I)
    for name in NAMES:
        words = re.sub(r"\s+".join(rf"\b{re.escape(w)}\b" for w in name.split()), name, words, flags=re.I)
    words = re.sub(r"\b[a-z][\d.]*\d\b", lambda m: m[0].upper(), words)
    # Each part of "DIVISION I - AIR SHOWS" begins with a capital.
    return re.sub(r"(^|\s[-–—]\s*|(?<=\b[A-Z\d])[–—]|:\s+)([a-z])", lambda m: m[1] + m[2].upper(), words)


def document(old, row, twins):
    id_, code, title, category, _, url, _, current_to, _ = row
    known = {r[0] for r in old.execute("SELECT key FROM figures")} if not hasattr(document, "known") else document.known
    document.known = known
    rows = old.execute("SELECT id,parent_id,number,title,body,level FROM sections WHERE document_id=? ORDER BY sort_order,id", (id_,)).fetchall()
    text = "\n".join(f"{r[3]}\n{r[4]}" for r in rows[:4])
    cancelled = any(re.match(r"cancellation notice", r[3], re.I) for r in rows[:4]) or bool(re.search(r"\bis (?:hereby )?cancel(?:led|ed)\b", text[:900]))
    currency = old.execute("SELECT page_modified,publisher_amendment_dates FROM document_currency WHERE document_id=?", (id_,)).fetchone() or ("", "[]")
    date = DATE.search(current_to or "")
    seen = "-".join(date.groups()) if date else (currency[0] or "")
    # What the page itself calls its last amendment. Without it, the newest date on the page, but never one that was still ahead
    # when the page was made: "effective 2026/11/19" on a page of October is a change to come, not the last one.
    stated = [ "-".join(m.groups()) for r in rows for m in re.finditer(r"last amendment to (?:standard|chapter)\s*:?\s*(\d{4})[-/.](\d{2})[-/.](\d{2})", f"{r[3]}\n{r[4]}", re.I)]
    amended = max(stated or [d for d in json.loads(currency[1] or "[]") if not seen or d <= seen] or [""])
    facts = {
        "code": CODES.get(code, code),
        "title": tidy_title(title), "status": "cancelled" if cancelled else "",
        "date": seen, "amended": amended,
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
        # "See also Subpart 605" or a date alone is no page: the row to the regulation and the source line say it.
        if (same and not text) or (text and heading.lower() in ("introduction", tidy_title(title).lower()) and SEE_ALSO.fullmatch(text)) or (same and SEE_ALSO.fullmatch(text)):
            index[sid] = above
            continue
        if same:
            heading = "Introduction"
        heading = re.sub(r"^[-–—]\s*", "", heading.rstrip(":")).strip() or "Introduction"
        if heading.isupper() and len(heading) > 5:
            heading = sentence(heading, short_forms(old))
        empty = not text and bool(re.search(r"\breserved\b|\bdeleted\b", heading, re.I))
        if empty:
            heading = "Reserved" if re.search("reserved", heading, re.I) else "Deleted"
        entries.append({"kind": "section" if text else "heading", "parent": above, "level": 0, "number": number, "title": heading,
                        "body": text, "history": "", "inforce": "", "definitions": [], "own_title": True, "status": "reserved" if empty else ""})
        index[sid] = len(entries) - 1
    return settle(entries, facts, twins)
