"""Read Justice Canada's consolidated XML (Open Government Licence - Canada).

One file in, one document out. Every word of the law in the XML ends up in
exactly one entry; scripts/content/check.py proves it.

Body format, shared with the reader in the app:
  * paragraphs are separated by a blank line, two spaces of indent per level;
  * a marginal note is a line of its own: [[note:Exception]];
  * tables are <table> with th/td, colspan and rowspan;
  * a figure that cannot be shown is a line: [[figure:official|caption]].
"""
import html
import re
import xml.etree.ElementTree as ET

LIMS = "{http://justice.gc.ca/lims}"
BLOCKS = {
    "Text", "Provision", "Paragraph", "Subparagraph", "Clause", "Subclause", "Definition", "Subsection",
    "ContinuedSectionSubsection", "ContinuedParagraph", "ContinuedSubparagraph", "ContinuedDefinition",
    "TableGroup", "FormulaGroup", "FormulaDefinition", "FormulaParagraph", "Formula", "Item", "List",
    "Heading", "ImageGroup", "FormGroup", "AmendedText", "ReadAsText", "SectionPiece", "Section",
    "SignatureBlock", "LineBreak", "Footnote", "ScheduleFormHeading", "RegulationPiece", "BillPiece",
    "RelatedOrNotInForce", "BilingualGroup", "BilingualItemEn", "BilingualItemFr", "Note", "Repealed", "Caption",
}
CHILD_INDENT = {"Paragraph", "Subparagraph", "Clause", "Subclause", "FormulaParagraph"}
SKIP = {"HistoricalNote", "Image", "AlternateText", "LongDescription", "colspec", "PageBreak"}


VAGUE = re.compile(r"^(?:(?:aeroplanes?|helicopters?|gliders?|balloons?|gyroplanes?|recreational|class \d|ultra-light aeroplanes?|and| |—|,)*"
                   r"(?:privileges(?: and requirements)?|rating|period of validity)|application|interpretation|general|requirements|"
                   r"general requirements?|prohibitions?|exceptions?|contents?|training|definitions?|size|components.*)$", re.I)


def squash(value):
    return re.sub(r"\s+", " ", value).strip()


def math(node):
    """MathML in reading order. A subscript stays next to its symbol: Mf, SGFy."""
    if not len(node):
        return node.text or ""
    parts = [math(child) for child in node]
    if node.tag == "mfrac" and len(parts) == 2:
        return f"({parts[0].strip()}) / ({parts[1].strip()})"
    if node.tag in ("munder", "munderover"):
        return parts[0] + "(" + ", ".join(p.strip() for p in parts[1:]) + ") "
    return "".join(parts)


def inline(node):
    """Text of one element, with no block children."""
    if node is None or node.tag in SKIP:
        return ""
    if node.tag == "MathML":
        return " " + squash(math(node)) + " "
    if node.tag == "Fraction":
        top, bottom = node.find("Numerator"), node.find("Denominator")
        return f"({squash(inline(top))}) / ({squash(inline(bottom))})"
    if node.tag in ("Leader", "LeaderRightJustified"):
        return " "
    if node.tag == "LineBreak":
        return " "
    out = [node.text or ""]
    if node.tag == "FormBlank" and not squash("".join(node.itertext())):
        return " ______ "
    for child in node:
        spaced = child.tag == "Label" or (child.tag in BLOCKS and child.tag != "Text")
        value = inline(child)
        out.append(f" {value} " if spaced else value)
        out.append(child.tail or "")
    return "".join(out)


def text(node):
    return squash(inline(node)) if node is not None else ""


def table(group):
    out = []
    for name in ("Caption",):
        for node in group.findall(name):
            if text(node):
                out.append(f"[[note:{text(node)}]]")
    for tab in group.iter("table"):
        title = tab.find("title")
        if title is not None and text(title):
            out.append(f"[[note:{text(title)}]]")
        rows = []
        for tgroup in tab.findall("tgroup"):
            count = max(1, int(tgroup.get("cols", "1")))
            names = {c.get("colname"): i for i, c in enumerate(tgroup.findall("colspec")) if c.get("colname")}
            for part in tgroup:
                if part.tag not in ("thead", "tbody", "tfoot"):
                    continue
                busy = {}
                for row in part.findall("row"):
                    cells, column = [], 0
                    for entry in row.findall("entry"):
                        while busy.get(column, 0):
                            column += 1
                        start = names.get(entry.get("namest") or entry.get("colname"), column)
                        while column < start:
                            if not busy.get(column, 0):
                                cells.append("<td></td>")
                            column += 1
                        end = max(start, names.get(entry.get("nameend"), start))
                        span, down = end - start + 1, int(entry.get("morerows") or 0) + 1
                        tag = "th" if part.tag == "thead" else "td"
                        attrs = (f' colspan="{span}"' if span > 1 else "") + (f' rowspan="{down}"' if down > 1 else "")
                        cells.append(f"<{tag}{attrs}>{html.escape(text(entry), quote=False)}</{tag}>")
                        for col in range(start, end + 1):
                            busy[col] = down
                        column = end + 1
                    while column < count:
                        if not busy.get(column, 0):
                            cells.append("<td></td>")
                        column += 1
                    busy = {col: left - 1 for col, left in busy.items() if left > 1}
                    rows.append("<tr>" + "".join(cells) + "</tr>")
        if rows:
            out.append("<table>" + "".join(rows) + "</table>")
    for child in group:
        if child.tag not in ("Caption", "table"):
            out += lines(child)
    return out


def lines(node, depth=0, inside=True):
    """Paragraph lines for one block element, children included."""
    tag = node.tag
    if tag in SKIP:
        if tag == "AlternateText":
            return []
        return []
    if tag == "TableGroup":
        return table(node)
    if tag == "ImageGroup":
        caption = text_of_image(node)
        return [f"[[figure:official|{caption}]]"]
    if tag in ("Text", "Repealed", "Note", "Caption", "TitleText", "LineBreak", "Formula", "FormulaConnector"):
        value = text(node)
        return ["  " * depth + value] if value else []
    if tag == "FormulaDefinition":
        term = text(node.find("FormulaTerm"))
        out = []
        for child in node:
            if child.tag != "FormulaTerm":
                out += lines(child, depth + (child.tag == "FormulaParagraph"))
        if out and not out[0].lstrip().startswith("("):
            out[0] = "  " * depth + term + " " + out[0].lstrip()
        else:
            out.insert(0, "  " * depth + term)
        return out
    if tag in ("Heading", "ScheduleFormHeading"):
        parts = [text(node.find("Label")), text(node.find("TitleText")), text(node.find("OriginatingRef"))]
        value = " ".join(p for p in parts if p)
        return [f"[[note:{value}]]"] if value else []
    if tag == "SignatureBlock":
        return ["  " * depth + text(node)] if text(node) else []
    out, label = [], text(node.find("Label"))
    note = text(node.find("MarginalNote")) if tag != "Section" or inside else ""
    loose = squash(node.text or "")
    if loose:
        out.append("  " * depth + loose)
    for child in node:
        if child.tag in ("Label", "MarginalNote"):
            continue
        out += lines(child, depth + (child.tag in CHILD_INDENT))
        tail = squash(child.tail or "")
        if tail:
            out.append("  " * depth + tail)
    if label:
        if out and not out[0].lstrip().startswith("[[") and not out[0].startswith("<table"):
            out[0] = "  " * depth + label + " " + out[0].lstrip()
        else:
            out.insert(0, "  " * depth + label)
    if note:
        out.insert(0, f"[[note:{note}]]")
    return out


def text_of_image(group):
    caption = text(group.find("Caption"))
    alternate = group.find("AlternateText")
    return (caption or (squash("".join(alternate.itertext())) if alternate is not None else "") or "Official figure").replace("|", "/")[:300]


def body_of(node):
    return "\n\n".join(line for line in lines(node, inside=False) if line.strip())


def history_of(node):
    return "; ".join(text(item) for item in node.iter("HistoricalNoteSubItem") if text(item))


def text_history(value):
    return squash(value)


def definitions_of(section):
    """(term, text, scope) for every English definition in a section."""
    found = []
    for item in section.iter("Definition"):
        first = item.find("Text")
        if first is None:
            continue
        terms = [text(t) for t in first.iter("DefinedTermEn")] if first.find("DefinedTermEn") is not None else []
        # Only the terms that open the definition are being defined.
        opening = squash(inline(first))
        terms = [t for i, t in enumerate(terms) if t and opening.find(t) <= sum(len(x) + 6 for x in terms[:i]) + 4]
        body = re.sub(r"\s*\((?:[^()]|\([^()]*\))*\)\s*$", "", "\n".join(s.strip() for s in lines(item)))
        # A word that is defined no more is no definition.
        if re.match(r"[^\n]{1,120}?\[Repealed, [^\]]*\]$", body):
            continue
        for term in dict.fromkeys(terms):
            found.append((term, body))
    # "In this section, critical surfaces means ...": defined in a sentence, not in a list.
    inside = {id(t) for item in section.iter("Definition") for t in item.iter("Text")}
    for block in section.iter():
        first = block.find("Text") if block.tag in ("Section", "Subsection") else None
        if first is None or id(first) in inside:
            continue
        sentence = squash(inline(first))
        for mark in first.iter("DefinedTermEn"):
            term = text(mark)
            if term and re.search(re.escape(term) + r"\W{0,3}\s*(?:means|includes?|has the same meaning)\b", sentence):
                body = "\n".join(s.strip() for s in lines(block))
                body = re.sub(r"^\[\[note:[^\n]*\]\]\n", "", body)
                found.append((term, re.sub(r"^(?:\d+\.\d+\s+)?(?:\(\d+(?:\.\d+)?\)\s*)?", "", body)))
    return found


def division_name(title):
    return bool(re.match(r"(?:Part|Subpart|Division|Subdivision|Chapter)\b", title, re.I))


def read(path, code):
    """Return {'meta': {...}, 'entries': [...]} for one XML file."""
    root = ET.parse(path).getroot()
    body = root.find("Body")
    if body is None:
        raise ValueError(f"{code}: no Body in the official XML")
    entries, stack = [], []

    def add(kind, level, number, title, text_, history="", inforce="", definitions=(), own=True, status=""):
        entries.append({
            "kind": kind, "parent": stack[-1][1] if stack else None, "level": level, "number": number, "title": title,
            "body": text_, "history": history, "inforce": inforce, "definitions": list(definitions),
            "own_title": own, "status": status,
        })
        return len(entries) - 1

    group = {"title": "", "section": ""}

    def heading(node):
        level = int(node.get("level", "1"))
        label, title = text(node.find("Label")), text(node.find("TitleText"))
        group["title"] = ""
        if level > 2 and not label and not division_name(title) and code == "SOR/96-433":
            # A plain group heading names the rule or rules under it.
            group["title"] = title
            return
        while stack and stack[-1][0] >= level:
            stack.pop()
        # "Division I — General" leaves "General" for a rule with no title at all.
        plain = re.split(r"\s+[—–-]\s+", title, maxsplit=1)
        group["section"] = plain[-1] if division_name(title) and len(plain) > 1 else "" if division_name(title) else title
        index = add("heading", len(stack) + 1, label, title or label, "", history_of(node),
                    status="reserved" if re.search(r"\[Reserved\]", title) else "repealed" if "[Repealed" in title else "")
        stack.append((level, index))
        if code != "SOR/96-433":
            group["title"] = title

    def section(node):
        number, own = text(node.find("Label")), text(node.find("MarginalNote"))
        rendered = body_of(node)
        rest = rendered[len(number):] if rendered.startswith(number) else rendered
        repealed = re.fullmatch(r"\[Repealed\b[^\]]*\]", rest.strip())
        title = own or group["title"] or group["section"]
        if not own and VAGUE.match(title) and stack:
            # "Privileges" alone says nothing. Division VIII — Airline Transport Pilot Licence does.
            home = re.split(r"\s+[—–-]\s+", entries[stack[-1][1]]["title"], maxsplit=1)[-1]
            if home not in ("General", title) and not division_name(home):
                title = home if title.lower() == "rating" else f"{home}: {title}"
        status = ""
        if repealed:
            status, title = "repealed", "Repealed"
        elif re.fullmatch(r"\[(?:Reserved)\b[^\]]*\]", rest.strip(), re.I) or title == "[Reserved]":
            status, title = "reserved", "Reserved"
        add("section", len(stack) + 1, number, title or number, rendered, history_of(node),
            node.get(LIMS + "inforce-start-date", ""), definitions_of(node), bool(own), status)

    def schedule(node, inner=False):
        head = node.find("ScheduleFormHeading")
        label = text(head.find("Label")) if head is not None else ""
        origin = text(head.find("OriginatingRef")) if head is not None else ""
        name = text(head.find("TitleText")) if head is not None else ""
        if node.get("id") in ("RelatedProvs", "NifProvs"):
            for piece in node.iter("RelatedOrNotInForce"):
                cite = text(piece.find("Heading")).lstrip("— ").strip()
                parts = [line for child in piece if child.tag != "Heading" for line in lines(child)]
                add("future" if node.get("id") == "NifProvs" else "related", 1, "",
                    ("Amendment not in force: " if node.get("id") == "NifProvs" else "Related provision: ") + cite,
                    "\n\n".join(parts), status="future" if node.get("id") == "NifProvs" else "related")
            return
        label = re.sub(r"^(SCHEDULE|APPENDIX|FORM|PART)\b", lambda m: m[1].capitalize(), label)
        title = " ".join(p for p in (name, origin) if p) or label
        kids = [c for c in node if c.tag != "ScheduleFormHeading"]
        # A schedule that carries whole sections or parts keeps them as entries.
        parts = [line for child in kids for line in lines(child)]
        gone = "[Repealed" in title and not parts
        add("schedule", len(stack) + 1, label, title, "\n\n".join(p for p in parts if p.strip()), history_of(node), status="repealed" if gone else "")

    for node in body:
        if node.tag == "Heading":
            heading(node)
        elif node.tag == "Section":
            section(node)
        elif node.tag == "Reserved":
            phrase = text(node)
            number = re.sub(r"\s*reserved\s*$", "", phrase.strip("[] "), flags=re.I).strip()
            add("reserved", len(stack) + 1, number, "Reserved", "", status="reserved")
        elif node.tag == "Schedule":
            schedule(node)
        elif node.tag != "HistoricalNote":
            raise ValueError(f"{code}: unexpected {node.tag} in Body")
    stack.clear()
    group["title"] = ""
    for node in root.findall("Schedule"):
        schedule(node)
    ident = root.find("Identification")
    meta = {
        "code": code,
        "short_title": text(ident.find("ShortTitle")) if ident is not None else "",
        "long_title": text(ident.find("LongTitle")) if ident is not None else "",
        "current_to": root.get(LIMS + "current-date", ""),
        "last_amended": root.get(LIMS + "lastAmendedDate", ""),
    }
    return {"meta": meta, "entries": entries}
