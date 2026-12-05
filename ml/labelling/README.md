# ml/labelling/: gold-set labelling page (P5-T3)

An offline page for labelling the 600-ticket gold set ([GOLD_SET.md](../data/GOLD_SET.md)) by
keyboard. Read [GUIDE.md](GUIDE.md) first. The page runs from disk with no network access (its
Content-Security-Policy blocks every connection) and shows only the ticket text: never the
stratum, flow, split or conversation id.

| File | Committed | What it is |
|---|---|---|
| `GUIDE.md` | yes | categories, boundary rules, sentiment, examples, recorded ambiguities |
| `index.html`, `app.js`, `style.css` | yes | the page |
| `batch-pass1.js`, `batch-pass2.js` | **no** (git-ignored) | ticket text, generated locally from the verified dataset |

## Label

From `ml/`:

```bash
uv sync
uv run python -m resolveai_ml.data.acquire D1 D7   # verified download (skipped if already present)
uv run python -m resolveai_ml.gold sample          # writes the two batches; sample.csv is unchanged
open labelling/index.html                          # pass 1 (any modern browser)
```

1. Label every ticket: **1–8** or **U** for the category, **Q/W/E** for negative/neutral/positive.
   The page moves on once both are set and saves after every key on this browser, so you can
   close it and resume. **N** writes a note (never copy ticket text), **← →** move, **G** shows
   the guide, *Next unlabelled* finds gaps.
2. Press **Export** at the end of every sitting (a dated JSON file in your downloads). Browser
   storage can be cleared; the exports are your backup, and *Restore from export* loads one back.
3. When all 600 are labelled, export and import:
   `uv run python -m resolveai_ml.gold import ~/Downloads/gold-pass1-…-600of600.json --pass 1`
4. Pass 2, **at least three days later**: open `labelling/index.html?pass=2`, label the 90 tickets
   (shown in a new order, without your first labels), export, and import with `--pass 2`. The
   import refuses a ticket labelled again less than three days after its first label.
5. `uv run python -m resolveai_ml.gold report` writes `ml/reports/gold/`.

Don't open `ml/data/gold/sample.csv` while labelling: it maps each position to its stratum.
