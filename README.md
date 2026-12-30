# Rules for Regs by PilotsDB

[Regs](https://pilotsdb.com) is a free app that keeps Canada's aviation acts and regulations on a pilot's iPhone and iPad, without internet. This folder keeps them up to date.

Once a week a job here reads the Department of Justice Canada's own files, compares every rule word for word, and publishes a small file with only what changed. If something looks wrong it stops, and pilots keep what they have.

- `site/` is what the app downloads. Only data, never code. Nothing about pilots is collected.
- `libraries/` is the library inside each released version of the app: acts and regulations whole, and only the numbers and headings of Transport Canada's documents.
- `scripts/` is the job itself.

## Source and licence

The acts and regulations come from [Justice Canada's open data](https://github.com/justicecanada/laws-lois-xml). Contains information licensed under the [Open Government Licence - Canada](https://open.canada.ca/en/open-government-licence-canada).

This is not an official version, and it is not made or endorsed by the Government of Canada. The official versions are on the [Justice Laws Website](https://laws-lois.justice.gc.ca/eng/).
