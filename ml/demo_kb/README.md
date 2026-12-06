# Demo knowledge base: Northwind Goods (P7-T3)

Twenty-five help articles for **Northwind Goods**, a fictional UK online store (decision D-09),
and a question set to evaluate knowledge base retrieval.

- **Synthetic and self-authored.** Written for ResolveAI by its AI coding assistant on
  2026-12-07; any resemblance to a real company's policies is coincidental. Part of this repository
  (MIT licence). Not real customer data.
- `articles/*.md`: Markdown with a small front matter (`title`, `category`: a ResolveAI ML label).
  Headings split each article into the sections that search indexes.
- `questions.jsonl`: 66 in-scope questions (`expected`: the article slugs that answer them; 3
  accept two) and 16 out-of-scope questions (`expected: []`) that the KB does not answer, for the
  reply assistant's "not enough information" gate. Written **before** the first retrieval run and
  not changed afterwards; questions are phrased as customers might, mostly not reusing the
  articles' wording, but by the same author, so overlap is higher than with real customers.
- Dev/test split: the parity of the first byte of sha256(question id), fixed in code.

The evaluation (`infra/scripts/kb-eval.sh`) and its report are in
[../reports/rag/](../reports/rag/RETRIEVAL_REPORT.md).
