"""Read search-words.txt: pilots' words, and the rules and official words they stand for."""
import pathlib
import re


def pieces(value):
    return [re.sub(r"\s+", " ", p.strip()) for p in value.split(",") if p.strip()]


def phrases(path=pathlib.Path(__file__).resolve().parent / "pilot-phrases.txt"):
    """What pilots type, by rule: {(document, number): [phrase, ...]}."""
    found = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            key, said = line.split(" | ", 1)
            target = tuple(x.strip() for x in key.rsplit(":", 1)) if ":" in key else ("SOR/96-433", key.strip())
            found.setdefault(target, []).extend(pieces(said))
    return found


def load(path=pathlib.Path(__file__).resolve().parent / "search-words.txt"):
    part, aliases, synonyms, links = "", [], [], []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if re.fullmatch(r"\[\w+\]", line):
            part = line[1:-1]
        elif part == "links":
            links.append(tuple(p.strip() for p in line.split("|")))
            if len(links[-1]) != 5:
                raise SystemExit(f"search-words.txt line {number}: a link needs five parts")
        else:
            left, right = line.split(" = ")
            if part == "rules":
                targets = [tuple(x.strip() for x in t.rsplit(":", 1)) if ":" in t else ("SOR/96-433", t) for t in pieces(right)]
                aliases += [(phrase.lower(), targets) for phrase in pieces(left)]
            else:
                synonyms += [(left.lower(), means) for means in pieces(right) if means.lower() != left.lower()]
    return {"aliases": aliases, "synonyms": synonyms, "links": links, "phrases": phrases()}
