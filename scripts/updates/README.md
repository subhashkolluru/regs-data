# New rules without a new build

1. **The weekly job** (`publish.py`, run by GitHub, `.github/workflows/update.yml`) downloads Justice Canada's files, builds the next library with the same builder as always, and compares every rule word for word with the official text.
2. It writes one small file per released app version (`patch.py`) with only the rows that differ, and a notice with its size, fingerprint and expected counts.
3. **The app** (`lib/updates.ts`, `lib/library-patch.ts`) reads the notice about once a day, downloads the file, applies it to a copy of the library it came with, checks the result, and changes over. Anything wrong: the copy is thrown away and the old library stays.

The job stops, and pilots keep what they have, when a rule differs from the official text, more than 60 rules in force disappear, a document goes missing, a date goes backwards, or more than 400 entries change at once. After a person looked, run it again with "accept".

- It covers the acts and regulations. Standards, circulars and alerts still come with a new version of the app: Transport Canada publishes no files for them.
- A new version of the app must carry the newest published library (`patch.py apply`), and that library goes into `libraries/` as `regs-VERSION.db.xz` (made with `slim.py`). Otherwise ids part ways and saved rules point at the wrong place.
- `UPDATES_URL` in `constants/content-version.ts` is the public address. Every released app keeps it for good, so it is on our own domain and can be pointed elsewhere. Empty means that the app never asks.
- `libraries/` holds `slim.py`'s version: the acts and regulations whole, and only numbers and headings of Transport Canada's documents, because the folder is public.
