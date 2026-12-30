"""The words a Standard defines for itself, from its own list of definitions.

A Standard can give a word a meaning of its own ("In these Standards ..."). Without these the app would show the general meaning
from section 101.01 for a word that the Standard defines differently.
"""
import re

LIST = re.compile(r"^\W*(?:definitions?|interpretation|applicability and definitions)\W*$", re.I)
QUOTED = re.compile(r'^(?:\([a-z\d]{1,3}\)\s*)?["“]?([^"“”]{2,90}?)["”]\s*(?:[-–—(]\s*)?(?:\(Note:[^)]*\)\s*)?(?:means|includes|has the|an? |the |any |is |refers|when )', re.I)
PLAIN = re.compile(r"^(?:\([a-z]{1,2}\)\s*)?(?:An?\s)?((?:[\w’'/().&-]+\s){0,7}?[\w’'/().&-]+?)\s*(?:[–—-]\s*)?(?:means|has the same meaning)\s")
DOTTED = re.compile(r"^([A-Z][\w’'/() -]{2,60})[.:]\s+[A-Z]")
STAMP = re.compile(r"^\((?:amended|effective|enacted)[^)]*\)$|^NSA\b", re.I)
FRENCH = re.compile(r"\s*\((?:[^()]|\([^()]*\))*\)\s*[.;]?\s*$")


def term_of(paragraph, dotted):
    m = QUOTED.match(paragraph) or PLAIN.match(paragraph) or (DOTTED.match(paragraph) if dotted else None)
    if not m:
        return ""
    term = re.sub(r"\s+", " ", m[1]).strip(' "“”-–—,')
    return "" if re.match(r"(?:which|that|this|these|where|it|the words|for the purposes?|in this|in these|note)\b|.*\b(?:in|of|to)$|\(\d", term, re.I) else term


def meanings_of(title, body):
    """[(term, text)] for one entry, or nothing when it is not a list of definitions."""
    if not LIST.match(re.sub(r"^[\d.]+\s*", "", title)) or not body:
        return []
    parts = [p.strip() for p in re.split(r"\n\n+", body) if p.strip()]
    dotted = sum(bool(DOTTED.match(p)) for p in parts) >= 2
    found = []
    for p in parts:
        term = term_of(p, dotted)
        if term:
            found.append([term, [p]])
        elif found and not STAMP.match(p) and not p.startswith(("[[", "<table")) and not re.match(r"\(\d+\)", p):
            found[-1][1].append(p)
    out = []
    for term, texts in found:
        texts[-1] = FRENCH.sub("", texts[-1]) or texts[-1]
        names = [t for t in re.split(r"\s+or\s+(?=[a-z])", term) if t] if re.match(r"[A-Z]{3,}\s+or\s", term) else [term]
        out += [(n, "\n".join(texts)) for n in names]
    return out
