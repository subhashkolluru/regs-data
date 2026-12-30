#!/usr/bin/env python3
"""The weekly run: read Justice Canada's files, build the next library, prove it, and write what the app downloads.

    python3 -I scripts/updates/publish.py --site DIR --libraries DIR [--xml DIR] [--version YYYY.M.D] [--accept]

--libraries  the library inside every released version of the app, as regs-VERSION.db.xz (slim.py). The newest one must
             come from the newest update, so ids never part ways.
--site       the folder that is served. For each library: VERSION.json (the notice) and the update it names.
Nothing is written to --site unless every step was good. A run that stops leaves pilots with what they have.
"""
import argparse
import datetime
import json
import lzma
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
CONTENT = HERE.parent / "content"
sys.path[:0] = [str(HERE), str(CONTENT)]
import build  # noqa: E402
import patch  # noqa: E402

SOURCE = "https://raw.githubusercontent.com/justicecanada/laws-lois-xml/main/"


def number(version):
    return tuple(map(int, version.split(".")))


def download(folder):
    for law in json.loads((CONTENT / "laws.json").read_text()):
        file = build.xml_path(folder, law[4])
        file.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(SOURCE + file.relative_to(folder).as_posix(), timeout=60) as answer:
                    file.write_bytes(answer.read())
                break
            except OSError as error:
                if attempt == 3:
                    raise SystemExit(f"{law[1]} could not be read: {error}")


def content(file):
    """Everything a pilot can see. The day we looked is not news."""
    db = sqlite3.connect(file)
    tables = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sections_fts%' AND name NOT IN ('meta','sqlite_sequence') ORDER BY name")]
    return {t: db.execute(f"SELECT {','.join(c for c in patch.columns(db, t) if c != 'retrieved_at')} FROM {t} ORDER BY 1,2").fetchall() for t in tables}


def official(file):
    """The part an update speaks for: acts, regulations and what the search needs for them."""
    db = sqlite3.connect(file)
    only = {"sections": f" WHERE id IN ({patch.JUSTICE})", "phrases": f" WHERE id IN ({patch.JUSTICE})", "definitions": f" WHERE section_id IN ({patch.JUSTICE})", "documents": " WHERE source_name='Justice Canada'", "figures": " WHERE 0"}
    return {t: sorted(db.execute(f"SELECT {','.join(patch.columns(db, t))} FROM {t}{only.get(t, '')}").fetchall()) for t in content(file) if t != "words_elsewhere"}


def run(*parts):
    done = subprocess.run([sys.executable, "-I", *map(str, parts)], capture_output=True, text=True)
    print(done.stdout.strip())
    if done.returncode:
        raise SystemExit(f"Held back: {done.stderr.strip() or 'the check found problems'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site", type=pathlib.Path, required=True)
    parser.add_argument("--libraries", type=pathlib.Path, required=True)
    parser.add_argument("--xml", type=pathlib.Path)
    parser.add_argument("--version")
    parser.add_argument("--accept", action="store_true", help="a person looked at the reasons and says it is right")
    args = parser.parse_args()
    args.site.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as place:
        place = pathlib.Path(place)
        bases = {}
        for file in args.libraries.glob("regs-*.db.xz"):
            version = re.fullmatch(r"regs-([\d.]+)\.db\.xz", file.name)[1]
            bases[version] = place / f"base-{version}.db"
            with lzma.open(file) as packed, bases[version].open("wb") as out:
                shutil.copyfileobj(packed, out)
        newest = max(bases, key=number)
        notice_file = args.site / f"{newest}.json"
        # What pilots have now: the newest app's library with its update.
        now, now_version = bases[newest], newest
        if notice_file.exists():
            notice = json.loads(notice_file.read_text())
            if notice["to"] != newest:
                now, now_version = place / "now.db", notice["to"]
                patch.apply(bases[newest], args.site / notice["file"], now)
        xml = args.xml or place / "xml"
        if not args.xml:
            download(xml)
        version = args.version or f"{datetime.date.today():%Y}.{datetime.date.today().month}.{datetime.date.today().day}"
        if number(version) <= number(now_version):
            version = ".".join(map(str, (*number(now_version)[:3], (number(now_version) + (0,))[3] + 1)))
        new = place / "new.db"
        run(CONTENT / "build.py", "--xml", xml, "--previous", now, "--out", new, "--version", version)
        run(CONTENT / "check.py", "--xml", xml, "--db", new, "--update")
        if content(new) == content(now):
            new, version = now, now_version
            print("Nothing new.")
        # Every library gets a notice, also when it is the newest itself: then the app can say so.
        made = []
        for base_version, base in bases.items():
            old = args.site / f"{base_version}.json"
            if new == now and old.exists() and json.loads(old.read_text())["to"] == version:
                continue
            file, notice, reasons = patch.make(base, new, place / "out", now)
            if patch.apply(base, file, place / "trial.db") != notice["check"] or official(place / "trial.db") != official(new):
                raise SystemExit(f"Held back: the update from {base_version} does not give the new library.")
            if reasons and not args.accept:
                raise SystemExit("Held back, a person should look: " + "; ".join(reasons))
            made.append((file, notice))
        for file, notice in made:
            shutil.copyfile(file, args.site / file.name)
            (args.site / f"{notice['from']}.json").write_text(json.dumps(notice, indent=1) + "\n")
            # The one before stays for phones that read the old notice a minute ago.
            for older in sorted(args.site.glob(f"{notice['from']}-to-*.patch"), key=lambda f: number(f.stem.split("-to-")[1]))[:-2]:
                older.unlink()
            print(f"{notice['from']} to {notice['to']}: {notice['rules']} entries, {notice['bytes']:,} bytes")


if __name__ == "__main__":
    main()
