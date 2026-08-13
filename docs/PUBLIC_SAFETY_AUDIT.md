# Public safety audit

Date: 2026-08-13

## Scope

This audit covers the public release tree, the fictional `sample-data/`, the generated browser screenshots/GIF/MP4 files, and the existing public Git history. Private development checkouts, local caches, logs, SQLite files, and personal location data are outside this repository and were not copied here.

## Checks performed

- Inspected the repository tree and `git status` before staging.
- Scanned tracked files and new public files for secret-like values (`sk-...`, Bearer tokens, authorization headers), personal Windows paths, iCloud paths, and local runtime names.
- Checked tracked filenames for `.env`, database, log, certificate, and private-key files.
- Parsed every JSON file under `sample-data/` with Python's UTF-8 JSON parser.
- Ran the repository tests with isolated temporary cache, log, output, environment, and pytest directories.
- Started the Streamlit app on localhost and searched the fictional `Example Region` with direct coordinates `35.005000, 139.005000`.
- Confirmed the demo remains useful when Overpass is unavailable: the local fictional region model is applied and its source is shown as `https://example.com/`.

## Results

- No secret-like value or personal machine path was found in the public tree scan.
- No runtime database, log, `.env`, certificate, or private-key file is part of the public sample release.
- Test result: **22 passed**.
- Browser smoke test showed fictional candidates, evidence/fact-vs-inference labels, local-source fallback, recommended visit order, and approximate theme courses.
- The app explicitly describes the route as straight-line distance, not turn-by-turn road navigation.
- The public screenshots, GIF, and silent MP4 contain only the fictional region and UI text; they contain no personal location history or real address.

## Data boundary

`Example Region`, its places, terrain, historical-road candidate, and place-name records are invented for reproducible demos. They are not real historical claims and should not be used as evidence about an actual place. External map and elevation services may be queried only when the operator enables them; network-derived candidates must be checked independently.

The optional OpenAI scoring path is disabled without `OPENAI_API_KEY`. Credentials are read from the process environment and are not stored in the repository.

## Limitations

The public MVP does not provide road-network routing, turn-by-turn navigation, access-right verification, safety judgment, or voice playback. A user must check actual roads, weather, terrain, private property, and local rules before walking. The local sample fallback is safe for demos because it is fictional, not because every future imported source will be safe.

No force-push, history rewrite, or deletion of the original public Git history was used.
