# Isolation & permission test harness (P2-T6)

Proves tenant isolation and permission enforcement for **every** route and **every** tenant
table, against the real PostgreSQL (as the runtime app role, with RLS) and the real API. It runs
inside the normal suite (`infra/scripts/test-backend.sh`, CI job "Backend"), and every test here
carries the `security` marker.

The P2-T1 to P2-T5 tests stay where they are. This package adds the parts that scale to new
modules: a registry that CI enforces, generic checks driven by it, and mutation testing that
shows the checks catch weakened controls.

## What it checks

| File | Proves |
|---|---|
| `test_route_inventory.py` | Every served route is declared in `registry.py`, and its **real dependency tree** enforces the declared access: public routes have no auth; others depend on `current_context`; protected routes carry exactly the declared `require(...)` permissions. Introspection is cross-checked against the OpenAPI schema. |
| `test_route_matrix.py` | The seeded system roles and each principal's permissions equal `EXPECTED_PERMISSIONS` (SECURITY_DESIGN.md §3, written out in `registry.py`; never read from the application), and an escalated grant is detected. Every non-public route: 401 for no or invalid tokens; for admin, agent and customer, success exactly when the **designed** role permissions include the route's, else 403. Alternative spellings (trailing slash, case, `//`, `./`, `../`, other prefixes, other methods) never return 2xx to anonymous users or customers. |
| `test_cross_tenant_routes.py` | Org B against org A: every route that takes an id answers 404 with the same body as a missing id, and A's resource is unchanged (A's own call succeeds). Every readable route answers 200 (or the matrix's 403), never contains an org A identifier, and does contain the org B identifiers it is declared to return (positive control). A's ids as pagination cursors are accepted (200, not a validation error) and applied (proven with an own cursor) and reveal nothing; an `organization_id` query parameter changes nothing; one in the body is rejected. |
| `test_rls_tables.py` | **Relation inventory:** every table, partitioned table, view, materialized view and foreign table in every non-system schema is declared (only the two named test probe tables are ignored; no name patterns); views must be `security_invoker`; materialized views and foreign tables must not be readable by the app role. Regression tests reproduce the view leak and the previously missed objects. **Per declared table:** RLS enabled and forced; app-role privileges as declared; a row is visible only in its own organisation (not with no, unknown, malformed or another organisation); cross-organisation INSERT, UPDATE, DELETE and moving rows are rejected. Where the app is allowed an operation, the probe has a positive control (same statement, own organisation, succeeds); where it never is (DELETE on soft-delete tables, catalogue writes, moving rows), the probe asserts the privilege/RLS SQLSTATE in every context. |
| `test_token_boundary.py` | Validly signed tokens with mixed claims (other org, other user's session, escalated role, stale `pv`, unknown ids) are refused. Revocation, expiry, deactivation and `pv` changes act immediately. Invitations and customer identities with the same email in two organisations stay separate. |
| `test_tenant_context_contract.py` | Every `TenantRepository` in `app/` (found automatically) starts its queries filtered on the context organisation; `TenantDb` is bound before any SQL; the organisation setting never outlives its transaction on a pooled connection. |
| `test_static_guards.py` | Source scans: sessions are bound with `bind_tenant()` first (or only call the pre-auth resolvers); no `session.get()` outside reviewed spots; raw connections only in reviewed modules; `set_config` only transaction-local; no code switches RLS off. Exceptions are listed in the file with reasons. |
| `test_harness_selftest.py` | The helpers detect what they claim to detect. |
| `test_mutation_manifest.py` | The mutation manifest is never empty, lists every `*.patch` file, and every listed patch exists (`mutation_manifest.py`, shared with the runner). |

## Registering a new module (required: CI fails otherwise)

When you add a route, add a `Route(...)` to `ROUTES` in `registry.py`:

```python
ROUTES = (
    ...,
    Route(
        "GET",
        f"{API}/tickets",
        Access.PROTECTED,
        frozenset({"tickets.read.all"}),
        prepare=lambda ctx: Call("GET", f"{API}/tickets"),
    ),
    Route(
        "PATCH",
        f"{API}/tickets/{{ticket_id}}",
        Access.PROTECTED,
        frozenset({"tickets.update"}),
        resource=Resource(
            create=create_ticket,  # makes one in ctx.org, returns its id
            call=lambda tid: Call("PATCH", f"{API}/tickets/{tid}", {"priority": "high"}),
            snapshot=lambda ctx, tid: listed_item(ctx, "/tickets", tid),
        ),
    ),
)
```

* `prepare` / `resource.call` must build a **valid** request, so a 403 is caused by permissions,
  not validation. `success` is the expected status for an allowed caller.
* A route with an id in its path needs a `Resource`; it is then automatically checked for
  cross-organisation 404s and "nothing changed".
* A GET route declares `own_ids` (ids of the caller's own organisation that must appear in the
  response: the positive control of the leak check) or `no_tenant_data=True`, and
  `paginated=True` if it takes the shared `cursor` parameter.
* If a new role or permission changes the design (SECURITY_DESIGN.md §3), update
  `EXPECTED_PERMISSIONS` in the same change, never by copying what the application returns.

When a migration adds a relation, declare it in `registry.py`: tenant tables in `TABLES`
(`TableKind.TENANT` for normal tenant data) plus an INSERT probe in `insert_for()`
(`test_rls_tables.py`); tables without an organisation in `GLOBAL_TABLES` with a reason; views in
`VIEWS`, created `WITH (security_invoker = true)`. Names in `GLOBAL_TABLES`, `VIEWS` and
`PROBE_OBJECTS` are schema-qualified.

Phase-specific scenarios that need more than this (customer "own tickets only", background jobs
with an organisation in the payload, vector search) add their own test files here using the same
`world`, `assertions` and registry.

## Mutation testing

`mutants/*.patch` are real source changes that each weaken one control (for example `require()`
lets everyone through, an RLS policy becomes permissive, the `pv` check is skipped, agents are
granted `users.manage`). `manifest.json` lists each of the 25 mutants with its detector tests.
The manifest is validated before anything runs: it must list at least one mutant, every listed
patch must exist, and every `*.patch` file must be listed.

```bash
infra/scripts/security-mutation.sh                 # all mutants (stack must run)
infra/scripts/security-mutation.sh --only rls_not_forced
```

The runner copies `backend/` to a temporary directory, applies a patch there (the working tree is
never touched), runs this package, and classifies the run:

| Result | Meaning |
|---|---|
| `CAUGHT` | Tests failed (exit 1), no setup errors, same test count as the baseline, and **at least one** of the mutant's declared detector tests failed (not necessarily all of them) |
| `SURVIVED` | Everything passed, or only non-detector tests failed: the harness has a gap |
| `BROKEN_PATCH` | The patch no longer applies: regenerate it against the current code |
| `INVALID` | Setup errors, collection errors, skipped tests, a different test count, a timeout, or `app` imported from outside the copy |

A clean baseline run comes first. The command exits 0 only if every mutant is `CAUGHT`; an
invalid manifest, an empty `--only`, or a run with no mutants exits non-zero. The mutation run
resets and migrates the shared `resolveai_test` database many times: never run it at the same time
as `infra/scripts/test-backend.sh`. CI runs it
in `.github/workflows/security-mutation.yml` on pull requests that touch the backend or this
harness, weekly, and on demand.

To add a mutant: change the code, `git diff -- <files> > mutants/<name>.patch`, restore the code
(`git checkout -- <files>`), and add an entry to `manifest.json`.
