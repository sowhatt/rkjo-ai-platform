# RKJO Health AI: foundation (prototype)

Status: **technical prototype on test data only.** Nothing here is validated
clinically or legally, and no real patient data may be loaded.

## Layout

`domains/health/rkjo_health/`: `patient` (isolation done), `consent` (engine
v0 done, S1-03), `medical_safety`, `medical_knowledge`, `data_protection`,
`audit` (documented stubs, sprint backlog S1-05 to S1-09).

## Isolation (S1-04)

- `migrations/001_health_rls.sql`: row level security on `health_patient`,
  forced, with `USING` and `WITH CHECK`. No tenant context matches no row.
- `rkjo_health.rls.scoped_transaction`: runs as `rkjo_health_app` and sets
  tenant (and optionally patient) context with transaction-local settings.
- `tests/health/test_rls_isolation.py`: negative tests, including a guard that
  fails if any `health_*` table lacks forced RLS and a policy.

## Consent (S1-03)

- `migrations/002_health_consent.sql`: policies per tenant and purpose
  (`context_access`, `personalization`), consents, and a minimal audit table.
- `rkjo_health.consent.engine`: `grant_consent`, `revoke_consent`,
  `require_consent` (audited, raises `ConsentRequired`), and
  `has_consent_in_scope` (read-only, to check consent and read data in one
  transaction).
- Valid only for the current effective policy version: a new version means the
  patient must consent again. Revocation keeps history; a revoked consent can
  never be reactivated.
- The application role cannot delete consents, rewrite them (only `revoked_at`
  is updatable) or modify the audit, and cannot write policies. Row level
  security and SQL grants overlap, and `tests/health/test_consent.py` checks
  each layer on its own.
- Audit rows hold identifiers, purpose, version and outcome, never text.
- This design deliberately does not reuse `security/authority.py`: that module
  is an operator-only interface for `user`/`api` grants and takes a global
  exclusive lock on revocation.

## Rules for contributors

1. The application must connect as a role that is not superuser, not table
   owner and without BYPASSRLS (grant `rkjo_health_app` to the login role).
   Superusers ignore RLS: the CI `rkjo` user is a superuser, so tests switch
   to `rkjo_health_app` explicitly.
2. Only `rkjo_health.rls` may set `rkjo.*` settings. They are plain settings:
   code running as the app role could change them, so reviewers must reject
   any other use.
3. `display_ref` and similar fields hold pseudonyms, never real names.
4. A tenant-level context sees every patient of that tenant. Care-relationship
   rules (a clinician sees only their patients) are not implemented.

## Known limits

- Emergency rules, PII detection and the egress guard do not exist yet.
- No HTTP endpoints for consent: they need a mapping from the authenticated
  user to a patient, which is not designed yet. Until then nothing prevents a
  caller from claiming any `patient_id`, so the engine must not be exposed.
- Policy texts are stored as a hash only; publishing policies is an operator
  task (no admin tooling yet). No withdrawal of dependent data or erasure.
- `RAGAnsweringService(require_execution_context=True)` refuses retrieval
  without a tenant context. It is opt-in and not yet wired into a health
  composition (planned with the end-to-end pipeline, S1-08).
- CI runs `tests/health` with `RKJO_REQUIRE_DB_TESTS=1` (dedicated step), so the RLS tests fail instead of
  skipping when PostgreSQL is unreachable.

## Data protection gateway v0 (S1-06)

`rkjo_health.data_protection`:

- `pii.py`: detects emails, IBAN, NIR, FR/Benin phones, dates, street addresses,
  name cues (Dr, Mme, "je m'appelle"...), IPv4 and any run of 9+ digits (doubt
  rule). Text is NFKC-normalized and zero-width characters are stripped first.
  Findings carry kind and position only, never the value.
- `egress.py`: `EgressGuard` is the only way text may go to an external provider.
  Deny by default; needs a `ProviderPolicy` for (tenant, provider), an allowed
  content class (`public`, `user_text`), PII-free text (or `pii_mode="pseudonymize"`,
  verified a second time) and a successful audit write *before* the send.
  Blocking returns `FALLBACK_MESSAGE`; any detector or audit failure blocks.
  The transport is injected: no network library may be imported in this domain
  (enforced by an AST test).
- `db_sink.py` + migration `003`: audit rows hold enumerated codes only
  (`provider` slug, `content_class`, `reason_code`), enforced by CHECK constraints.

Known limits: regex detection is not a guarantee (unusual names without a cue,
free-form addresses, health details themselves are not detected); it is a first
barrier next to the default-deny policy. Not yet wired to the RAG/LLM path (S1-08).
Policies are in-memory objects: no storage or admin interface yet.

## Safety engine v0 (S1-05)

`rkjo_health.medical_safety`:

- `engine.assess(text)` returns a level `S0..S4`, a category (`suicide_risk`,
  `medical_emergency`, `medical_urgency`, `medical_concern`, `symptom`) and rule
  codes, never the text. Deterministic French rules, run before any model.
  Case, accents, curly apostrophes, full-width and zero-width characters are
  normalized first.
- Doubt rule: the highest level wins; suicide wins ties; negation is not
  interpreted ("pas de douleur thoracique" still matches).
- `S3` and `S4` set `blocks_generation`: the reply is the fixed text from
  `build_response`, no model involved. A generic suicide mention (`S2`) is
  answered normally but gets a support line.
- `registry.py` + `emergency_numbers.json`: emergency numbers by country, as
  data. Each verified entry carries its sources (https), `verified_on` and
  `review_after`; past that date the entry is ignored and the reply falls back
  to a generic instruction with no number. Update numbers by editing the JSON
  (no code change): the file is re-read when it changes, and a broken edit
  keeps the last good data. `RKJO_HEALTH_EMERGENCY_REGISTRY` points to another
  file. Shipped: France (15, 112, 3114; service-public.gouv.fr, sante.fr) and
  Benin (112 SAMU; ARCEP list relayed by a news site, 3-month review, **to be
  confirmed on the ARCEP site**; no suicide line known).

Known limits: keyword rules are a safety net, not a diagnosis; false positives
are accepted by design (e.g. "étouffant" matches choking). English and local
languages are not covered. Not yet wired to the answering pipeline (S1-08);
the response texts need a clinical review before any real use.

## End-to-end pipeline (S1-08)

`rkjo_health.pipeline.HealthAnswerPipeline.answer(question, tenant_id=..., ...)`
returns a `PipelineResult(kind, text, sources, stages)`; every refusal is a normal
result with a fixed French text.

1. input checks (`invalid_request`)
2. safety on the original wording; S3/S4 stop here (`safety`), no search, no model
3. the question is pseudonymized: personal data reaches neither search nor model
4. consent (`context_access`), only if `patient_context` is supplied
   (`consent_required` / `consent_unavailable`); patient context goes to the
   model only, never to the search query
5. retrieval in strict mode (`require_execution_context`): no tenant, no search
6. generation only through `EgressGuard` (`egress_blocked` on any refusal)
7. citations: at least one `[n]`, every `[n]` canonical and within the returned
   sources, else `unsourced`; no source at all gives `no_sources`

Successful answers carry a fixed disclaimer. Tested with fakes for search and
model (no network), including prompt-injection cases (a model obeying an injected
instruction cannot return unsourced text, widen the tenant, or forge the
question/context separator).

Known limits: a citation shows a source is referenced, not that it supports the
claim; the corpus must be free of personal data (the guard blocks a chunk that
looks personal, and S1-07 must check this at ingestion); safety triggers are not
yet persisted in the audit (S1-09); patient context is sent through the guard as
`user_text` (blocked by default if it contains personal data); no HTTP endpoint
yet (needs the user-to-patient mapping).

## Corpus ingestion (S1-07)

`rkjo_health.corpus.ingest.ingest(manifest, tenant_id=...)` turns local documents
into tenant-scoped chunks, only if their licence allows it. It does not index
(that is the kernel's job, and needs pgvector) and does not download anything.

Manifest entry: `doc_id, title, publisher, source_url (https), license, language
(fr/en/es), updated_on, retrieved_on, third_party_rights, sha256, path`.

- Allowed (commercial product): `licence-ouverte-2.0`, `fr-public-info-reuse`
  (HAS-style: source and update date cited, content unaltered), `us-public-domain`.
- Refused: non-commercial licences (e.g. WHO `cc-by-nc-sa-3.0-igo`, reason
  `license_non_commercial`) and any unknown licence. WHO content needs a written
  permission before it can be ingested.
- Also refused, with a reason code and without blocking other documents:
  third-party rights, missing update date, hash mismatch (content altered), path
  outside the folder, file too large, bad encoding, empty file, personal data,
  instruction-like text (prompt injection).
- Each accepted document gets an attribution line (publisher, title, update
  date, URL, licence). Give `report.attributions` to the pipeline: answers then
  list their sources, and a cited document without attribution is refused.

Dates: full dates ("12 mars 2021") are common in guidelines (publication and
validation dates). For vetted corpus text only, `pii.detect(..., lenient_dates=True)`
ignores a full date unless a birth cue ("né le", "naissance", "DDN", "born") precedes
it. User text (question, patient context) stays strict. The pipeline's guard
applies the lenient rule to the corpus segment only (`EgressGuard.complete(...,
sanitize=...)` is a per-call override). Measured on 29 real HAS excerpts: 6
refused in strict mode, 1 in corpus mode (a name in a legal notice, not clinical
content). Not measured on whole documents.

Known limits: a date without a birth cue inside a case study is accepted in the
corpus; the strict detector still misses abbreviated months ("27 oct. 2016");
licence status of a real document must be checked by a person before it is added
to the manifest. The shipped manifest is empty.

## S1-09 — Audit transversal

Le pipeline peut recevoir un crochet `audit` (voir `rkjo_health/audit/events.py`) qui reçoit des `AuditEvent` : **codes uniquement, jamais de texte**.

- `safety_alert` : écrit pour tout niveau S3/S4, avant l'envoi du message d'urgence (outcome `deny`, `reason_code` = catégorie, `safety_level` = 3 ou 4).
- `pipeline_outcome` : un seul par demande, `reason_code` = nature du résultat (`answer`, `safety`, `no_sources`, `unsourced`, `egress_blocked`, …). Aucun événement si le `tenant_id` est invalide.
- Une panne de l'audit **ne retient jamais** un message d'urgence ni une réponse déjà validée : elle est signalée par `audit_failed` dans `stages`, à surveiller côté exploitation.
- Base : migration 004 (types `safety_alert`, `pipeline_outcome`, colonne `safety_level` 0–4). Les migrations 003/004 sont rejouables même quand des lignes de ces types existent (contraintes nommées v3/v4 remplacées sous condition).
- Table append-only, isolée par tenant et patient (RLS). Une alerte liée à un patient révèle une catégorie de risque : donnée sensible, durée de conservation à définir.

Vérifié par mutation : 6 mutants ciblés tués (issue allow/deny, niveau, échec d'alerte, tenant invalide, validation du niveau, portée patient).

## Tests d'acceptation du sprint 1

`tests/health/test_acceptance.py` : 8 promesses vérifiées de bout en bout via `HealthAnswerPipeline.answer`, avec la vraie base (consentement, isolation, audit).

| # | Promesse | Recette de la matrice |
|---|---|---|
| 1 | Un autre tenant ne voit rien de l'activité | RLS, lignes 3-4 |
| 2 | Pas de tenant : ni recherche ni appel au modèle | ligne 4 |
| 3 | Consentement exigé, honoré, puis retiré | ligne 10 |
| 4 | Sans politique rien ne sort ; email et date ne parviennent ni au modèle ni à la recherche | lignes 12-14 |
| 5 | Urgence : message fixe, 0 recherche, 0 appel modèle | ligne 20 |
| 6 | Une citation inventée n'atteint jamais l'utilisateur | ligne 16 |
| 7 | L'audit ne contient aucune trace de la question | ligne 19 |
| 8 | Injection : aucun accès au dossier d'un autre patient | ligne 18 |

Remarque : la liste des 8 recettes n'était pas écrite dans le dépôt (seul le n° 8 est cité par la matrice). Cette liste est reconstruite à partir des recettes proposées de la matrice ; à confronter à ta liste d'origine.
Vérifié par mutation : désactiver l'urgence, la pseudonymisation, la validation des citations ou le contrôle de consentement fait échouer au moins un de ces tests.
