# ResolveAI — Risks, Limitations & Mitigations

> Status: **Phase 0 — approved 2026-12-01**  ·  Phase 0 deliverable 14
> Likelihood / Impact: L = low, M = medium, H = high.

| ID | Risk | L | I | Mitigation |
|---|---|:-:|:-:|---|
| R-01 | **No suitable real labelled dataset for all 8 categories.** Public labelled sets are synthetic or domain-specific. | H | H | Combine D1 + labelled D2 subset; hand-labelled gold eval set; report synthetic vs realistic metrics separately; document limitation. **P5-T1/T2:** D2 is not used (licence); D7 ABCD (MIT) now supplies *Technical Problems*, *Product Complaints* and the gold set's text (role-played, not real tickets; AI_ML_STRATEGY §2.4). |
| R-02 | **Synthetic data gives inflated accuracy** (e.g. 99%), which looks fake. | H | M | Headline metric is on the realistic gold set; cross-split near-duplicate removal; explain the gap in MODEL_EVALUATION.md. **P5-T2 measured it:** 57% of D1 test texts have a training near-duplicate (similarity ≥ 0.9) under a random split. |
| R-03 | **Dataset licences** incompatible (e.g. NC clauses) or misunderstood. | M | M | Verify in P5-T1; data card per dataset; raw data never redistributed; non-commercial nature stated. **Done in P5-T1:** licences verified and recorded (ml/data/LICENSES.md); only D1 (CDLA-Sharing-1.0) acquired; NC and unverified sets excluded. |
| R-04 | **Free hosting cannot run transformers/LLMs** (RAM/CPU). | H | M | `full` vs `lite` profiles; ONNX/precomputed embeddings; passages-only RAG on demo; recorded video of full features. |
| R-05 | **Free tiers change or disappear** (HF Spaces Docker already appears to need a paid plan). | M | M | Provider-agnostic Docker image + env config; re-verify in Phase 13; alternatives listed. |
| R-06 | **Cold starts** (Render ~15 min sleep, Neon scale-to-zero) make the demo look broken. | H | M | "Waking up demo" screen polling `/health`; keep-warm only within free hours; README sets expectations. |
| R-07 | **pgvector HNSW + tenant filter** returns fewer than K results (post-filtering). | M | M | pgvector ≥ 0.8 iterative scans; exact search below a size threshold; recall test. |
| R-08 | **Cross-tenant data leak** through a forgotten filter, a background job, or vector search. | M | H | 4-layer isolation incl. RLS + automated isolation suite in CI. |
| R-09 | **LLM hallucinated policy** in drafts. | M | H | Sufficiency gate, strict prompt, citation validator, mandatory human approval, low temperature, eval set. |
| R-10 | **Prompt injection** in customer text or KB. | M | M | LLM has no tools/actions; delimiting; output only a draft; KB writable only by admins. |
| R-11 | **Local hardware too weak** for 7B models. | M | L | 3–4B quantised models; LLM optional; model size is a config value. |
| R-12 | **Scope creep / burnout**: 10 modules is a lot for one developer. | H | H | Core/Enhancement tags; MVP cut line; strict one-task-at-a-time workflow. |
| R-13 | **Analytics wrong but plausible-looking.** | M | H | Written metric definitions; fixture-based exact-value tests; tooltips with definitions. |
| R-14 | **Anomaly detector false alarms** on small orgs/low counts. | H | M | Minimum absolute thresholds; seasonality handling; evaluation on injected anomalies; dismiss feedback. |
| R-15 | **Pickle/joblib artifact security.** | L | H | Only load registry artifacts with checksum verification; never user uploads. |
| R-16 | **Attachments on ephemeral hosting** disappear on restart. | H | L | Disable uploads in `lite` with `RESOLVEAI_ATTACHMENTS_ENABLED=false` (P3-T5); S3-compatible optional; a missing file is a 404, never a broken download; documented. |
| R-17 | **Upstash command quota** exhausted by idle worker polling. | M | M | Don't run a Redis worker in `lite`; inline jobs. |
| R-18 | **Neon 1 GB cap** reached → writes fail. | M | M | Demo data cap + nightly reseed + storage in readiness check. |
| R-19 | **Vercel Hobby non-commercial clause.** | L | L | Portfolio use only; stated in README. |
| R-20 | **SLA "pending pauses clock"** complexity. | M | L | v1 documents the clock does not pause; ENH adds pause intervals via events. |
| R-21 | **ARQ is in maintenance-only mode** (found in P1-T3: bug-fix releases only; last 0.28.0, Apr 2026). It also pins the Redis client to `redis<6` while redis-py is at 8.x. | M | M | Keep ARQ behind the planned `enqueue()` abstraction so jobs never import ARQ directly; re-evaluate before Phase 5 (when real jobs arrive). Maintained alternatives: SAQ, Taskiq, RQ, Dramatiq. **Decision pending (owner).** |

## Known limitations (to state publicly)
- English only. Customer-support datasets are partially synthetic.
- Hosted demo runs reduced AI; full capabilities require local run.
- No inbound email/social channels in v1.
- Model accuracy figures are for the documented datasets, not for any real company's tickets.
