# ml/labelling/: gold-set labelling page (P5-T3)

> **Optional.** Human labelling was deferred on 2026-12-06 and no labels exist
> ([GOLD_SET.md](../data/GOLD_SET.md)). The tools work if anyone labels the sample later.

A local page for labelling the 600-ticket gold set ([GOLD_SET.md](../data/GOLD_SET.md)) by
keyboard. Read [GUIDE.md](GUIDE.md) first. `gold label` serves it on this computer only (127.0.0.1) and saves to disk as you go; its
Content-Security-Policy allows no other connection. It shows only the ticket text: never the
stratum, flow, split or conversation id.

| File | Committed | What it is |
|---|---|---|
| `GUIDE.md` | yes | categories, boundary rules, sentiment, examples, recorded ambiguities |
| `index.html`, `app.js`, `style.css` | yes | the page |
| `batch-pass1.js`, `batch-pass2.js` | **no** (git-ignored) | ticket text, generated locally from the verified dataset |
| `progress-pass1.json`, `progress-pass2.json` | **no** (git-ignored) | your labels so far, saved by `gold label`; no ticket text |

## Label

Once, from `ml/` (skipped if the dataset and batches already exist):

```bash
uv sync
uv run python -m resolveai_ml.data.acquire D1 D7   # verified download
uv run python -m resolveai_ml.gold sample          # writes the two batches; sample.csv is unchanged
```

Every sitting, from `ml/`:

```bash
uv run python -m resolveai_ml.gold label           # pass 1; opens the page in your browser
```

1. The page opens with short instructions. Press **1–8** or **U** for the category and
   **Q / W / E** for the sentiment (or click). The next ticket opens by itself. **←** goes back,
   **G** shows the guide, **?** shows the instructions again.
2. **Saving is automatic.** After every label the green line at the top reads
   "✓ Saved to disk at …". The labels go to `labelling/progress-pass1.json` (git-ignored) and
   also stay in the browser. If the line turns orange, the terminal window was closed: run the
   command again and reload the page. Nothing is lost.
3. Stop whenever you like: close the tab and press **Ctrl+C** in the terminal. Run the same
   command next time to carry on.
4. When all 600 are labelled: `uv run python -m resolveai_ml.gold import --pass 1`.
5. Pass 2, **at least three days later** (calendar days, UTC, per ticket):
   `uv run python -m resolveai_ml.gold label --pass 2`, then `... import --pass 2`. The import
   refuses a ticket labelled again too soon.
6. `uv run python -m resolveai_ml.gold report` writes `ml/reports/gold/`.

The server listens on 127.0.0.1 only, serves only the page files and accepts only this page's
saves. A save never removes labels: each one is merged with the file and the newer label wins.
The previous version is kept as `progress-passN.bak`. *Download a backup copy* and
*Load a backup copy* are still there as an extra safety net. Opening `index.html` directly as a
file still works, but then labels are kept only inside that browser and the page says so.

Don't open `ml/data/gold/sample.csv` while labelling: it maps each position to its stratum.
