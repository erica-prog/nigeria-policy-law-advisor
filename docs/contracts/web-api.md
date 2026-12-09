# Contract: web API v1

Base path `/api`. All bodies are JSON unless stated. Authentication is the `pa_session`
HttpOnly cookie set by login. Changes to this file go through the lead architect
(`AGENTS.md` rule 9). The FastAPI app also serves the OpenAPI document at `/docs`.

## Error format

Every non-2xx response has exactly this shape:

```json
{ "error": { "code": "matter_not_found", "message": "Matter not found." } }
```

Codes: `unauthenticated` (401), `invalid_credentials` (401), `matter_not_found` (404),
`document_not_found` (404), `not_found` (404), `matter_read_only` (403),
`claude_key_required` (403), `matter_exists` (409), `unsupported_document` (415),
`upload_too_large` (413), `validation_error` (422, adds `details: [{loc, msg}]`),
`invalid_api_key` (400), `rate_limited` (429), `anthropic_unreachable` (502),
`llm_unavailable` (503), `server_not_configured` (503), `internal_error` (500).
`message` is written by the server and never contains exception text, file paths or
secrets; in particular no response, log line or error ever contains an API key.

## Source reference (citation) schema

```json
{
  "id": "c1",
  "kind": "evidence",
  "document": "supply-agreement.docx",
  "locator": "Section 4",
  "cited_as": "Section 4(2)",
  "page": 1,
  "quote": "verbatim text of the retrieved passage",
  "url": null,
  "doc_type": "generic",
  "jurisdiction": null,
  "trust_kind": "evidence" | "firm" | "authority" | "web",
  "tier": "matter" | "firm" | "authority" | null
}
```

- `kind`: `evidence` (uploaded case material: proves facts), `authority` (statutes,
  rules, judgments: supports legal propositions), `web` (official web source). In this
  MVP `kind` is derived from the chunk's `doc_type`: `statute` and `judgment` are
  `authority`; every other uploaded document is `evidence`; web results are `web`.
- `document`: source file name, or page title for `web`.
- `locator`: the chunk locator as stored (`Order 5 Rule 3`, `Paragraph 11`,
  `Section 2`); `null` for `web`. `cited_as` is the string the model wrote, which may be
  a pinpoint inside `locator`.
- `page`: integer page (paragraph-block proxy for DOCX) or `null`.
- `quote`: the retrieved passage verbatim. Always present for `evidence` and
  `authority`; `null` for `web` (the fallback records URLs, not spans).
- `url`: only for `web`.

The server emits a citation only when the locator resolves to a chunk that was retrieved
for that request. Unresolved locators appear in `unsupported_citations` and set
`faithful: false`.

## Jurisdictions

Every `jurisdiction` field (upload form, ask, analyze, chat, and on source references) is
a taxonomy id from `src/policy_advisor/jurisdictions/data/taxonomy.json`: today
`ng-federal`, `ng-lagos`, `us-federal`, `us-ny`. The prototype's values `federal` and
`lagos` remain accepted as aliases of the first two and are returned as their ids. A
value outside the taxonomy is rejected with `422` (`unknown_jurisdiction` on upload,
`validation_error` elsewhere). `null` means no filter.

## Endpoints

### Health and identity

- `GET /api/health` -> `{ "status": "ok", "llm_configured": true, "shared_key_allowed": false }`.
  No auth. `llm_configured` is the server-level view (is a key in `.env` at all);
  `shared_key_allowed` mirrors `ALLOW_SHARED_ANTHROPIC_KEY`. Whether a particular user
  can get answers is on `/api/me`.
- `GET /api/me` -> `User = { "username": "jdoe", "display_name": "Jane Doe", "tenant_id": "default", "role": "lawyer",
  "advisor_ready": true, "key_source": "user" | "shared" | null,
  "recent_password_resets": [ { "issued_by": "ada", "completed_at": "..." } ] }`
  (revision 4; see "Invitations and password reset"). `advisor_ready` is
  true when a key can be resolved for this user (revision 3); `key_source` says whose.
- `GET /api/session` -> `{ "user": User | null }`. Always `200`, with or without a valid
  cookie, so the client can bootstrap without a 401 in the browser console. No auth.

### Auth

- `POST /api/auth/login` `{ "username": "jdoe", "password": "..." }` ->
  `200 User` and sets the cookie. Wrong or unknown
  credentials -> `401 invalid_credentials` (same response for both).
- `POST /api/auth/logout` -> `204`, clears the cookie.
- There is no public sign-up. An admin invites colleagues and issues password-reset links
  (see "Invitations and password reset" below); `scripts/add_user.py` still creates the first
  admin of a firm.

### Claude key (revision 3, bring your own key)

Each user pays Anthropic for their own questions. The key is stored encrypted at rest
on the server and is never returned, logged or echoed in an error; only its last four
characters are ever shown.

- `GET /api/me/claude-key` -> `ClaudeKey = { "configured": false, "last4": null,
  "source": "user" | "shared" | null, "advisor_ready": false }`. `configured` means this
  user has a key on file; `source` is whose key the advisor would use right now
  (`shared` only when the server allows its own key to be shared and the user has none).
- `PUT /api/me/claude-key` `{ "api_key": "sk-ant-..." }` -> `200 ClaudeKey`. The server
  checks the format (starts with `sk-ant-`, no whitespace, plausible length), then
  verifies the key with the cheapest real Anthropic call (`models.list(limit=1)`) before
  storing it. `400 invalid_api_key` when the format is wrong or Anthropic rejects it,
  `502 anthropic_unreachable` when Anthropic could not be reached (the key is not
  stored), `429 rate_limited` after 5 attempts per user per minute,
  `503 server_not_configured` if `AUTH_COOKIE_KEY` is still the insecure default (keys
  are encrypted with a key derived from it, so the server refuses to store anything).
- `DELETE /api/me/claude-key` -> `204`, idempotent.

Ask, analyze and chat use, in this order: the user's own key; the server's `.env` key
if `ALLOW_SHARED_ANTHROPIC_KEY=true`; otherwise they fail with `403 claude_key_required`
(a permission problem for this user, not a server outage, hence not 503). Uploads and
history keep working without a key. Web uploads are indexed from the original text
and are not translated (so they can be reviewed without a Claude call per chunk)
and is skipped when there is none.

### Matters

`DELETE /api/matters/{id}` -> `204`. Removes the case, its documents and its chat.
The shared library returns `403 matter_read_only`. Another user's case returns `404`.

### Matters (list and create)

Matter ids match `^[a-z0-9][a-z0-9-]{1,63}$`. Since revision 2 the browser client never
shows an id; it shows `title`.

- `GET /api/matters` -> `{ "matters": [Matter] }` where
  `Matter = { "id", "owner", "read_only", "document_count", "title", "created_at",
  "updated_at" }`. `title` is `null` until the first chat message derives one (or the
  caller set it at creation); `created_at`/`updated_at` are ISO-8601 UTC strings or
  `null` for legacy matters. Ordered most recently used first. Includes the shared
  `phase1-demo` matter with `read_only: true` and the fixed title
  `"Reference library (shared, read-only)"`, always last.
- `POST /api/matters` `{ "id"?: "smith-v-acme-2026", "title"?: "Late invoices" }` ->
  `201 Matter`. Both fields optional (revision 2): without `id` the server generates
  `case-<12 hex>`; without `title` the first chat message sets it. `409 matter_exists`
  if an explicit id is taken. `title` is 1-80 characters.
- `GET /api/matters/{matter_id}` -> `Matter`. `404 matter_not_found` unless owned or
  shared.

### Documents

`Document = { "name", "status": "queued"|"processing"|"ready"|"failed", "job_id",
"chunk_count", "error" }`. `error` is a curated message, only for `failed`.

- `GET /api/matters/{id}/documents` -> `{ "documents": [Document] }`.
- `POST /api/matters/{id}/documents` multipart `file` (`.pdf` or `.docx`, up to
  `MAX_UPLOAD_MB`), optional form field `jurisdiction` (a jurisdiction id, see
  "Jurisdictions" above; unknown values -> `422 unknown_jurisdiction`) ->
  `202 Document` with status `queued`. Shared matter -> `403 matter_read_only`.
- `GET /api/matters/{id}/documents/{name}` -> `Document` (poll for status).
- `DELETE /api/matters/{id}/documents/{name}` -> `204`. Removes the chunks, the retained
  original and its record.
- `GET /api/matters/{id}/documents/{name}/original` -> the uploaded bytes as received
  (`Content-Type` from the upload, `Content-Disposition` attachment, `X-Content-SHA256`).
  Owner only, as for every matter route; the shared library and a document whose
  processing has not reached `ready` -> `404 document_not_found`.

### Ask

`POST /api/matters/{id}/ask`

```json
{ "question": "When must the defence be filed?", "allow_web": false,
  "jurisdiction": null, "language": "en" }
```

Response `200`:

```json
{
  "answer": "... [Source: Order 5 Rule 3] ...",
  "source": "corpus",   // "corpus" (the matter), "library" (the matter had nothing; the shared
                        // reference library did - citations are authority), "web", or "none"
  "faithful": true,
  "unsupported_citations": [],
  "citations": [SourceReference],
  "retrieved": [SourceReference],
  "avatar_state": "verified_source",
  "usage": { "input_tokens": 0, "output_tokens": 0 }
}
```

- `source`: `research` (the research agent; mixed provenance, see Chat),
  `corpus` (answered from this matter's documents and citation-checked),
  `web` (official-source fallback; only when `allow_web` is true and the corpus had
  nothing), `none` (nothing relevant found).
- `citations`: resolved `[Source: ...]` tags in order of first appearance. For `web`
  answers these have `kind: "web"`.
- `retrieved`: every passage shown to the model, so the client can list "passages
  consulted". Empty for `web` and `none`.
- `403 claude_key_required` when no key can be resolved for this user (see *Claude
  key*); `503 llm_unavailable` when the model call itself failed.

### Analyze

`POST /api/matters/{id}/analyze` `{ "case_facts": "...", "jurisdiction": null,
"language": "en" }` -> `200`:

```json
{
  "issues": [{
    "issue": "Whether the notice was validly served",
    "arguments": [{ "side": "claimant", "summary": "...",
                    "authorities": [{ "locator": "Order 7 Rule 2", "relevance": "...",
                                      "source": SourceReference | null }] }],
    "assessment": "...",
    "confidence": "strongly supported",
    "unverified": false
  }],
  "overall_position": "...",
  "disclaimer": "...",
  "missing_evidence": [{ "issue": "...", "note": "No passage in this matter's documents was retrieved for this issue." }],
  "contradictions": [],
  "counterarguments": [],
  "citations": [SourceReference],
  "avatar_state": "verified_source"
}
```

`missing_evidence` lists issues for which nothing in the matter was retrieved
(`confidence == "no authority found in corpus"`). `contradictions` and
`counterarguments` are reserved and always empty in v1: the prototype's reasoning chain
does not produce them yet, and the API will not invent them. Each side's `arguments`
inside an issue are the closest existing output. `authorities[].source` is `null` when
the locator did not resolve; such issues are already `unverified: true`.

### Chat (revision 2)

The chat-first client sends every message here; the server decides what to run. Ask and
analyze above remain available and unchanged.

`POST /api/matters/{id}/chat`

```json
{ "message": "Acme stopped paying our invoices in March...", "allow_web": false,
  "intent": "auto", "jurisdiction": null, "language": "en" }
```

- `intent`: `auto` (default: the server decides), `analyze` (the user pressed the
  "Analyse my case" chip), `ask` (force a question).
- Routing, in this order:
  0. If uploads are still `queued` or `processing` and nothing is searchable yet, the
     reply is `mode: "question"` with `avatar_state: "listening"` and a bubble that names
     the files ("I'm still reading …"). The model is not called, and the reply does not
     say the case has no documents.
  1. Analysis is wanted when `intent == "analyze"`, or when `intent == "auto"` and this
     is the first user message of a conversation that has no analysis yet (never for the
     shared read-only library, whose first message is a question).
  2. Analysis wanted **and the matter has documents** -> `mode: "analysis"` via the
     analyze pipeline with `case_facts = message`.
  0. A playbook selector (docs/29) runs first: when the message and the jurisdiction
     match a playbook, the reply carries its id in `playbook`, its notice replaces the
     generic one, and the research agent runs under its tool allow-list and checklist.
     A matched playbook may choose the mode (analysis needs documents).
  3. `intent: "research"`, or analysis wanted **and the matter has no documents** ->
     `mode: "research"`: the research agent (docs/28) over the matter, the shared
     libraries, the registry's connectors and, when `allow_web` is true, official
     websites. `answer.source` is `"research"`; every citation carries its own `kind`
     and `trust_kind`; `answer.run_id`, `answer.tool_calls` and `answer.budget_exhausted`
     describe the run. Labelled as research, never as evidence.
     `notice` is set and no `evidence` citation can appear (there are no documents).
  4. Otherwise `mode: "question"`: the ask pipeline with the caller's `allow_web`.

Response `200 ChatReply`:

```json
{
  "id": "5f1c...", "role": "assistant", "created_at": "2026-09-29T22:10:00+00:00",
  "mode": "analysis" | "research" | "question",
  "playbook": null | "investigations-ng" | "investigations-us" | "immigration-ng" | "immigration-us",
  "bubble": "I have analysed your case: 2 issues, 1 without support in your documents. The details are below.",
  "notice": null | "This is legal research across your documents, the reference library, official sources and (when allowed) official websites. ...",
  "avatar_state": "verified_source",
  "citations": [SourceReference],
  "answer": AskResponse | null,
  "analysis": AnalyzeResponse | null,
  "chips": [{ "label": "Ask a follow-up question", "action": "ask" }]
}
```

- Exactly one of `answer` (question, research) and `analysis` (analysis) is set;
  `citations` and `avatar_state` mirror it. Citations use the source-reference schema
  above with the same `kind` labels.
- `bubble` is one short sentence for the speech bubble; `notice` is a caveat the client
  must show next to the reply (`research` always; `question` when `source == "web"`).
- `chips[].action` is one of `analyze`, `add_documents`, `ask_web`, `ask`. The client
  decides what each does (run analysis, open the file picker, resend with `allow_web`,
  focus the composer). Labels are display text only.
- Errors as for ask/analyze: `404 matter_not_found` (ownership is checked before any
  document listing or retrieval), `403 claude_key_required`, `503 llm_unavailable`,
  `422 validation_error`.

Side effects for owned matters: the user message and the reply are appended to the
matter's conversation; `updated_at` is set; if the matter has no `title` and this is
the first user message, `title` becomes the first ~60 characters of the message, cut at a
word boundary with `…`. Nothing is stored for the shared read-only library.

`GET /api/matters/{id}/chat` -> `ChatHistory`:

```json
{ "title": "Acme stopped paying our invoices in March and terminated the…",
  "has_analysis": true,
  "messages": [ { "id", "role": "user", "text", "created_at" }, ChatReply, ... ] }
```

Empty `messages` for the shared library.

### Chat jobs (revision 3, live progress)

`POST .../chat` stays synchronous. The browser client uses the job form instead so the
speech bubble can narrate what the advisor is doing. Same request body, same routing,
same side effects.

- `POST /api/matters/{id}/chat/jobs` (body as for chat) -> `202 ChatJob` with
  `status: "queued"`. The key check (`403 claude_key_required`) happens before the job
  is created.
- `GET /api/matters/{id}/chat/jobs/{job_id}` -> `200 ChatJob`. The job must belong to
  this matter **and** to the logged-in user; anything else is `404 not_found` (a job id
  is never confirmed to exist for someone else, and the shared library's jobs are still
  per user). Finished jobs are kept for 15 minutes.

```json
{ "job_id": "8f0e...", "status": "queued" | "running" | "done" | "failed",
  "stage": "reading_documents" | "searching_web" | "researching" | "checking_citations" | "writing" | null,
  "stages": ["reading_documents", "writing", "checking_citations", "writing"],
  "reply": ChatReply | null,
  "error": { "code": "llm_unavailable", "message": "..." } | null }
```

- `stage` is the current stage while `running`; `stages` is the sequence so far, in
  order, emitted by the pipeline where the work actually happens (retrieval, the web
  fallback, the model call, the faithfulness/judge checks). Analysis emits them per
  issue, so the same stage may repeat.
- Exactly one of `reply` (`done`) and `error` (`failed`) is set. `error` uses the error
  codes above; internal failures are `internal_error` with a generic message.
- Clients poll about every 700 ms.

## Avatar state

`avatar_state` is one of `idle`, `listening`, `verified_source`, `web_source`,
`unverified`, `no_results`, computed server-side:

| Condition                                    | `avatar_state`    |
| -------------------------------------------- | ----------------- |
| `source == "none"`                            | `no_results`      |
| `source == "web"`                             | `web_source`      |
| `source == "corpus"` and `faithful == false`  | `unverified`      |
| `source == "corpus"` and `faithful == true`   | `verified_source` |
| analysis: no issue has retrieved support      | `no_results`      |
| analysis: any issue `unverified`              | `unverified`      |
| analysis: otherwise                           | `verified_source` |

`listening` is set by the client while a request is in flight; `idle` is the resting and
error state. The client shows a caption per state and keeps it in sync with the frame.

## Versioning

Unversioned path for the MVP. Additive changes (new optional fields) need no version
bump; removing or renaming a field requires `/api/v2` and a note here.

Revision 2 (chat-first client) was additive only: `Matter.title/created_at/updated_at`,
optional `MatterCreate.id/title`, and the `chat` endpoints. No field was removed or
renamed.

Revision 3 (bring-your-own key, live progress) is additive as well: `User.advisor_ready`
and `key_source`, `Health.shared_key_allowed`, `GET /api/session`, the
`/api/me/claude-key` endpoints, and the `chat/jobs` endpoints. One **behaviour** change
is deliberate and flagged: ask, analyze and chat now answer `403 claude_key_required`
instead of `503 llm_unavailable` when the caller has no usable key; `503` remains the
code for a failed model call.


## Tenancy (docs/31)

- `User` carries `tenant_id` and `role` (`admin` | `lawyer` | `reviewer`). Login fails
  with `403 no_tenant` for an account that is in no firm.
- A matter outside the caller's firm is `404 matter_not_found` everywhere, enforced by
  the database policies, not only by the handlers.
- `Matter.shared_with` lists the users of the same firm the matter is shared with.
- `POST /api/matters/{id}/share` `{ "username": "kemi", "can_write": false }` -> `200
  Matter`; owner only (`403 not_owner`); a user outside the firm is `404 user_not_found`.
  `DELETE /api/matters/{id}/share/{username}` -> `204`.
- A `reviewer` gets `403 role_forbidden` on `POST /api/matters` and `403
  matter_read_only` on uploads and deletes; a share with `can_write` does not change
  that.


## Usage (docs/32)

- `GET /api/usage?days=30&scope=me` -> `{ "scope": "me", "days": 30, "by_kind": [{ "kind":
  "model", "calls": 12, "input_tokens": 48210, "output_tokens": 9120, "estimated_usd": null }],
  "by_matter": [{ "matter_id": "case-...", "calls": 7, ... }] }`. `estimated_usd` is null
  until the deployment configures `MODEL_PRICES`. `scope=tenant` needs the `admin` role
  (`403 role_forbidden` otherwise); the database policies bound the rows to the caller's
  firm in either case.


## Bulk analysis (docs/33)

- `POST /api/matters/{id}/bulk` `{ "schema_id": "contract", "documents": null | [...],
  "ceiling_tokens": null | 2000000, "backend": null | "sync" | "batch" }` -> `202 BulkJob`
  = `{ "job_id", "matter_id", "schema_id", "schema_version", "documents", "status":
  "queued" | "running" | "waiting_batch" | "paused_ceiling" | "done" | "failed" | "cancelled",
  "backend", "triage_model", "escalation_model", "ceiling_tokens", "spent_tokens",
  "done_documents", "flagged_documents", "error", "created_at", "finished_at" }`. Writable
  matter and the caller's key required; `400 unknown_schema | unknown_documents | no_documents`.
  `error` on a `done` job names the documents that were not extracted
  (`"N of M documents not extracted: doc (reason); ..."`); a job is `failed` only when no
  document could be extracted (docs/33, "When one document fails").
- `GET /api/matters/{id}/bulk` -> `{ "jobs": [BulkJob] }`; `GET /api/matters/{id}/bulk/{job_id}`
  -> `BulkJob`.
- `POST /api/matters/{id}/bulk/{job_id}/resume` `{ "ceiling_tokens": 4000000 }` -> `202 BulkJob`
  (`409 cannot_resume` unless the job is paused or failed and the ceiling exceeds the spend);
  `POST .../cancel` -> `200 BulkJob`.
- `GET /api/matters/{id}/bulk/records/{schema_id}?document=` -> `{ "records": [{ "document",
  "schema_id", "schema_version", "job_id", "record", "evidence_spans", "confidence", "model",
  "flagged", "created_at" }] }`.
- `GET /api/matters/{id}/bulk/findings/all?status_filter=open` -> `{ "findings": [{ "id",
  "job_id", "kind", "severity": "info" | "review" | "high", "summary", "documents",
  "evidence", "status": "open" | "reviewed" | "dismissed", "created_at" }] }`.


## Artefacts (docs/35)

- `GET /api/templates?kind=memo` -> `{ "templates": [{ "template_id", "kind": "memo" | "slides",
  "name", "is_default", "shared" }] }`.
- `POST /api/matters/{id}/artefacts` `{ "instruction", "kind": "memo" | "slides" | "both",
  "template_id": null | "memo-default", "jurisdiction": null, "allow_web": false }` -> `201
  Artefact` = `{ "artefact_id", "matter_id", "kind", "title", "status": "draft" | "reviewed" |
  "approved" | "rejected", "instruction", "outline", "manifest", "has_docx", "has_pptx",
  "template_id", "run_id", "created_by", "created_at", "updated_at" }`. Writable matter and
  the caller's key; `502 draft_failed` when the run ended without a valid outline.
- `GET /api/matters/{id}/artefacts` -> `{ "artefacts": [Artefact] }`; `GET
  /api/matters/{id}/artefacts/{artefact_id}` -> `Artefact`.
- `GET /api/matters/{id}/artefacts/{artefact_id}/file?format=docx|pptx` -> the file as an
  attachment; `404 not_found` when the artefact has no file of that format.


## Review (docs/36)

- `POST /api/matters/{id}/artefacts/{artefact_id}/review` `{ "action": "review" | "approve" |
  "reject" | "reopen", "note": null | "..." }` -> `200 Artefact` with the new `status`;
  `403 role_forbidden`, `409 wrong_state`, `409 immutable` (approved artefacts never change).
- `POST /api/matters/{id}/bulk/findings/{finding_id}/review` `{ "action": "review" |
  "dismiss" | "reopen", "note" }` -> `200 Finding`; same refusals.
- `GET /api/matters/{id}/artefacts/{artefact_id}/events` and `GET
  /api/matters/{id}/bulk/findings/{finding_id}/events` -> `{ "events": [{ "id",
  "subject_kind", "subject_id", "action", "from_status", "to_status", "username", "role",
  "note", "created_at" }] }`.
- `GET /api/matters/{id}/review-queue` -> `{ "artefacts": [Artefact], "findings": [Finding] }`:
  artefacts in `draft` or `reviewed`, findings in `open` or `reviewed`, oldest first.
- Roles: `review` needs access; `approve`, `reject` and `dismiss` need `reviewer` or
  `admin`; `reopen` needs write access.


## Tenant settings, holds and retention (docs/37)

- `GET /api/tenant` -> `{ "tenant_id", "name", "residency": null | "ng" | "us",
  "retention_days_matter", "retention_days_firm", "deployment_residency", "retention_min_days" }`.
- `PUT /api/tenant` (admin) `{ "name"?, "residency"?, "retention_days_matter"?,
  "retention_days_firm"? }` -> `200 Tenant`; `400 residency_not_honoured` when the deployment's
  database is not where the firm asks; `400 retention_too_short` below the floor.
- `POST /api/matters/{id}/hold` `{ "on": true, "reason": "..." }` -> `200 Matter` with `hold`
  and `hold_reason`; owner or admin (`403 not_owner`); the shared libraries refuse.
- `GET /api/tenant/retention-events` (admin or lawyer) -> `{ "events": [{ "id", "matter_id",
  "action": "deleted" | "would_delete" | "skipped_hold", "reason", "counts", "actor", "created_at" }] }`.


## Invitations and password reset (docs/43)

Revision 4, additive. One **behaviour** change is flagged: a session issued before its
user's password changed through a link answers `401 unauthenticated` on every route, and
`GET /api/session` returns `{ "user": null }` for it.

- `POST /api/tenant/invitations` (admin) `{ "username": "carol", "display_name": "Carol
  Counsel", "role": "lawyer" | "reviewer" | "admin", "email"? }` -> `201 OneTimeLink`. The
  account joins the admin's firm with no password. `409 user_exists`; `400
  invalid_invitation` for a username outside 2 to 64 lowercase letters, digits, `.`, `-`, `_`.
- `POST /api/tenant/users/{username}/reset-link` (admin) -> `201 OneTimeLink`; voids the
  user's earlier open links, and **at once** clears the user's password and ends their
  sessions (behaviour: their next request answers `401`; they can log in again only
  through the link). An admin as the target, the caller included, is `403
  admin_reset_by_operator`: admins are reset by the operator with
  `scripts.manage_tenants reset-link <username>`.
- `User.recent_password_resets` (on login, `GET /api/me` and `GET /api/session`): resets of
  this user's password completed in the last 90 days, newest first, at most 5. `issued_by`
  is the issuing admin's username, or `"(operator)"`. The client shows them after login so
  a reset the user did not ask for is seen. Additive; empty for most users. A user whose own firm (first membership, the one login uses)
  is not the admin's, or none, is `404 user_not_found`; a second membership in the
  admin's firm does not count.
- `OneTimeLink` = `{ "username", "purpose": "invite" | "reset", "token", "link_path":
  "/#/set-password/<token>", "expires_at" }`. The token appears in this response only; the
  admin hands the link over. The client keeps it in the URL fragment and sends it only in
  request bodies.
- `POST /api/auth/one-time-link` `{ "token" }` -> `200 { "username", "display_name",
  "purpose", "expires_at" }`; consumes nothing. Unknown, used, expired, or issued by a firm
  that is no longer the user's own: `410 link_invalid`.
- `POST /api/auth/one-time-link/complete` `{ "token", "password" }` -> `204`; sets the
  password, spends the link and the user's other open links. `410 link_invalid`; `400
  weak_password` (fewer than 12 characters, more than 72 bytes, fewer than 5 different
  characters, or the username) leaves the link usable. The user then logs in with
  `POST /api/auth/login`.
- A NUL character in a username, display name, email or token is `422
  validation_error`, as for any other malformed body.
