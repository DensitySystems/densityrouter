# Leaves

These three files are a review snapshot from before the effort flag was sent. For how to run the router, read `README.md`. For the rules, read `USAGE.md` and `docs/TERMINOLOGY.md`. When a leaf disagrees with those pages, follow those pages.

Open one leaf for one historical fact, then stop. Do not fill a gap the opened code does not show.

Where `README.md`, `USAGE.md`, or `docs/TERMINOLOGY.md` and a leaf disagree, those pages follow the opened code in `dispatcher.py`, `harness_call.py`, `drconfig.py`, `usage_layer.py`, and `densityrouter.defaults.json`. The leaves were not rewritten. Those pages do not add a fact that code does not show.

Live selection is in `live.py`, not in the older leaves.

| leaf | open it for | stop when |
|---|---|---|
| `code-ops.md` | What the opened code does in `dispatcher.py`, `harness_call.py`, `drconfig.py`, `usage_layer.py`, and `densityrouter.defaults.json`: precedence, each gate, the usage term, invoke refuses, redaction, profiles, harness add / edit / remove | the fact is one of those gates or the leaf marks it not on file |
| `feature-locks.md` | What the opened tests lock, and what they do not lock: effort word and path keys, breaker, budget zones, reserve floor, explanation object, routing profiles, classifier negation | the fact is one locked case or the leaf marks it not on file |

`code-ops.md` is the code. `feature-locks.md` is the tests. A result both state is in force. A string one of them gives and the other does not (the explanation code `half-open busy`, the breaker test's skip why `breaker half-open probe busy`) stays two facts. Do not merge them into one string.
