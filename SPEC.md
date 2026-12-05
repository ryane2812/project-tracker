# Project Tracker: Specification

Status: requirements complete, not yet implemented. Date: 2026-12-04.

## 1. Objective

A small self-hosted web app, running as one Docker container on an Unraid server, that keeps an easily updated list of everything the owner is working on and the stage each item is at. It must be quick to update by hand, from a phone or a desktop, and equally easy to update by talking to an AI, either in a built-in chat or through a REST API that outside agents (Home Assistant, Open WebUI, etc.) can call later.

Success means the owner can answer "what am I working on and where is each thing?" in one glance, and can update any project in a few seconds by tapping or by saying something like "I got the jig table done today."

## 2. Background and context

- Single user. Reached on the home LAN, or from outside through Tailscale. It is never exposed to the public internet.
- Many projects are ongoing and never finish (home automation, network tinkering, builds), so "Done" is not the only end state.
- The owner already runs Ollama (local LLM) and Linkwarden (bookmark manager) and wants both integrated.
- The owner dislikes due dates. A soft, optional "hoped-for" date is acceptable.
- Visual reference: three clickable layout mockups were made during the interview (cards, status board, table). The owner chose the **table with filter chips** for desktop and **cards** for phone. The mockups use sample data only.

## 3. Scope

### In scope (v1)
1. Web UI: project list (table on desktop, cards on phone), project detail view, settings, archive view.
2. Per-project, editable stage lists.
3. Notes: an editable "next step", an editable notes box, and an append-only dated activity log.
4. Tags (categories), priority via manual ordering, an Ongoing flag, an optional hoped-for date, archiving.
5. REST API with token authentication covering everything the UI does except deletion.
6. Built-in chat panel backed by the owner's Ollama server, using the same actions as the API.
7. Linkwarden integration: show a project's linked collection or tag, add links, trigger snapshots.
8. Docker packaging for Unraid with data persisted in the appdata folder.

### Out of scope (v1)
- Multiple users, accounts, sharing.
- Due dates, reminders, notifications, overdue styling.
- Voice interface, and the Home Assistant / external agent hookup itself (only the API it will use is in scope).
- Deleting anything through the API or chat.
- Cloud LLM providers (Ollama only for v1).
- Native mobile apps (a responsive web app is enough).

## 3a. Key decisions (from the interview)

| Topic | Decision |
|---|---|
| Build vs buy | Custom app, kept small and simple |
| Stages | Per-project stage lists. A **+** between two stages inserts one. A **−** on a stage removes it. Default list for a manual create: Idea, Planning, In Progress, Blocked/Waiting, Done. |
| Fields | Name, tags, stage list and current stage, next step, notes, activity log, priority/manual order, Ongoing flag, optional hoped-for date, Linkwarden link, archived flag |
| Ongoing work | Stages may loop (move back to an earlier stage) and a project may sit in its last stage. There is an Ongoing flag and an Archive. |
| Notes model | Both: an append-only dated log and an editable notes box, plus a "next step" field |
| Stack | Single Docker container, Python (Flask or FastAPI) and SQLite |
| Agent access | REST API in v1, external agent hookup later |
| Built-in chat | Yes, using local Ollama with a configurable URL and model |
| Access | LAN plus Tailscale. No login on the web UI. API token for API clients. |
| Main screen | Table with filter chips on desktop, cards on phone |
| Links | Linked to a Linkwarden collection or tag, shown live |

## 4. Functional requirements

### 4.1 Projects

Each project has:

| Field | Type | Notes |
|---|---|---|
| id | integer | primary key |
| name | text, required | unique among non-archived projects (case-insensitive) |
| tags | list of text | free-form, created as needed |
| stages | ordered list of stages | at least 1 stage; see 4.2 |
| current_stage | reference to a stage | exactly one |
| next_step | text | editable, short |
| notes | text | editable, longer free text |
| ongoing | boolean | default false |
| hoped_for_date | date, optional | informational only |
| sort_order | number | manual ordering, see 4.4 |
| linkwarden_ref | optional (type: collection or tag, id, display name) | see 4.8 |
| archived | boolean | default false |
| created_at, updated_at | timestamps | |
| last_activity_at | timestamp, derived | time of the most recent log entry or edit; used for sorting and for AI priority suggestions |

### 4.2 Stages

- Each project owns its own ordered stage list. A stage has a name and a position.
- **Insert:** a **+** control between any two stages (and at the ends) inserts a new stage there and prompts for its name.
- **Remove:** a **−** control on each stage removes it. If the removed stage is the current stage, the current stage moves to the previous stage (or the next one if it was first). A project must keep at least one stage, so the last remaining stage cannot be removed.
- **Rename and reorder** stages in the detail view.
- **Set current stage:** tapping a stage sets it as current. The current stage can be moved to any stage in either direction (loops are allowed).
- Stage changes are recorded as automatic log entries (for example "Stage: Buy tools → Build room").
- A manual create starts with the default list. A create through chat starts with the list the owner and the AI agree on.

Per-step details (added after v1 feedback): every stage ("step") has its own notes text and a checklist of tasks. Tasks can be added, reworded and ticked through the web app, API and chat; removing a task is web-app only. Ticking a task writes an automatic log line. Replacing the stage list keeps the notes and tasks of steps whose name is unchanged. The project list view does not load step notes or tasks.

### 4.3 Notes and activity log

- **Activity log:** append-only entries, each with timestamp, text, and source (`web`, `chat`, or `api`). Entries cannot be edited or deleted in v1. Automatic entries (stage changes, archive, etc.) are marked as such.
- **Next step:** one editable short text field.
- **Notes:** one editable free-text box.
- API and chat clients must only **append** to the log, so an agent cannot overwrite the owner's history. Changing the notes box or next step is allowed.

Photo of notes (added after v1 feedback): the chat accepts up to 3 pictures (JPEG, PNG or WebP, shrunk in the browser). A vision model configured in Settings transcribes them in a separate call; the chat model then works from the transcription text and may only propose (propose_project with per-step notes and tasks, or propose_project_update with additions only). Proposals need Confirm. Pictures are not stored. A model that cannot read images produces a clear error naming the Settings field.

### 4.4 Ordering and priority

- No separate high/medium/low field. Priority is the owner's manual order.
- The list view has a "My order" sort that follows `sort_order`; the owner drags (or uses move up/down controls on touch screens) to reorder. The table can also be sorted by name, tag, or progress; this does not change `sort_order`.
- New projects go to the top of "My order" unless the owner specifies otherwise.
- The list may grow large. The owner can ask the AI for priorities ("what should I work on?"), see 4.9. The AI's suggestions never change `sort_order` on their own.

### 4.5 Tags

- Free-form text tags, created implicitly when used. A project can have several.
- The filter chips list all tags in use plus "All". Selecting a chip filters the list; one chip at a time is enough for v1.
- The AI may suggest tags when creating or updating a project. Suggestions are proposals the owner accepts or edits.
- Tags are normalized for matching (trim, case-insensitive), and the first-used capitalization is displayed.

### 4.6 Ongoing flag and archive

- `ongoing` projects show an "Ongoing" badge and are never treated as finished or overdue.
- Archiving hides a project from the main list but keeps it searchable in an Archive view. Archived projects can be restored. Archiving is the only "removal" available to the API and chat.
- Permanent deletion exists only in the web UI, behind a confirmation. It is not available through the API or chat.

### 4.7 Hoped-for date

- Optional date shown softly on the detail view and as a small text on the card/row.
- No due/overdue state, no color change, no reminders.

### 4.8 Linkwarden integration

- Each project may be linked to **one** Linkwarden collection or **one** tag. The link is set in the project detail view by choosing from lists fetched from Linkwarden.
- The project detail view shows a "Links" section: the bookmarks in the linked collection or tag, fetched live (title, URL, optionally tags), with a manual refresh.
- The tracker may **create** a bookmark in Linkwarden (in the linked collection, or tagged with the linked tag) from the UI, the API, or chat.
- The tracker may ask Linkwarden to **snapshot ("archive")** a link. In Linkwarden's API this triggers a page capture (screenshot, PDF, saved copy). It is not a hidden/archived flag.
- The tracker **never deletes** links, collections or tags in Linkwarden. It also never edits existing bookmarks in v1.
- Settings hold the Linkwarden base URL; the Linkwarden API token comes from the Dockge stack's environment (see 7). If Linkwarden is unreachable or the token is invalid, the Links section shows a small "Linkwarden unavailable" message with the reason, and the rest of the project page works normally.
- Implementation note: Linkwarden's documented API includes `GET/POST /api/v1/links`, `GET/POST /api/v1/collections`, `GET /api/v1/tags` and `PUT /api/v1/links/:id/archive`, with bearer-token authentication. Endpoint behavior and query parameters must be verified against the owner's installed Linkwarden version before implementation.

### 4.9 Built-in chat

- A chat panel in the web app, reachable from every screen.
- Backed by the owner's Ollama server. The server URL and model name are configured in Settings. The model must support tool calling.
- The chat can call the same actions as the REST API (section 6), and never any action that deletes a project, log entry, note or Linkwarden content:
  - list and search projects
  - create a project (see below)
  - change a project's name, tags, next step, notes, ongoing flag, hoped-for date
  - add, remove, rename and reorder stages; set the current stage
  - append activity log entries ("I got X done today" becomes a log entry on the right project)
  - archive and restore a project
  - read a project's linked Linkwarden bookmarks, add a bookmark, trigger a snapshot
  - **recommend what to work on** (see below)
- **Priority suggestions.** The owner can ask things like "what should I work on?", "what should I do in the next two hours?" or "which projects have stalled?". The AI looks at the tracker's data only: current stage, next step, notes, recent log activity (`last_activity_at`), the Ongoing flag, hoped-for date, tags, and the owner's manual order. It returns a short ranked list with a one-line reason for each, based on what is actually in the tracker, and says so when it lacks information instead of guessing. The owner can narrow the request in plain words (a tag, time available, "something small", "something blocked"). The suggestion is advice only: the AI may offer to reorder the list accordingly, and changes `sort_order` only after the owner confirms.
- With a large list, the chat works from compact project summaries (name, tags, stage, next step, `last_activity_at`) and fetches full notes and logs only for the shortlisted projects, so it stays fast with a local model.
- **Creating a project through chat is a conversation.** The owner and the AI work out the stages together and the AI may propose tags. The AI presents a proposed project (name, stages, current stage, tags, next step) and **nothing is saved until the owner confirms**.
- Other write actions are executed when requested and shown in the chat (for example "Added log entry to Garage frame shop"), with an easy way to see the result. If the AI is unsure which project the owner means, it asks instead of guessing.
- Conversations are stored in the SQLite file, listed by date, and can be reopened.
- If Ollama is unreachable, or the model fails or cannot use tools, the chat shows a clear error. The rest of the app keeps working.

## 5. User experience

### 5.1 Main screen

- Header with the title and a **+ New project** button. A chat button opens the chat panel.
- **Filter chips** across the top: All plus each tag. Horizontally scrollable on narrow screens. A search box beside them filters by name, tag, next step and notes, so the list stays usable as it grows.
- **Desktop (wide screens): table.** Columns: Project, Category (tags), Stage (current stage name), Progress (a bar and "n/m"), Next step, Status (Active, Waiting, Ongoing as derived, see below). Sortable by Project, Category and Progress, plus "My order". Rows open the detail view.
- **Phone (narrow screens): cards.** One card per project: name, Ongoing badge if set, tags, a segmented stage bar where tapping a segment sets the current stage, "Stage n of m · name", and the next step. Tapping the card body opens the detail view. Tap targets are at least 44 px.
- The layout switches automatically by screen width; both layouts share the same data and the same filters.
- Status in the table: "Ongoing" if the flag is set; otherwise derived from the current stage (the project's last stage is shown as "Complete"; a stage named "Blocked" or "Waiting" case-insensitively is shown as "Waiting"; otherwise "Active"). This is a display hint only and is not stored. (Assumption, see section 11.)

### 5.2 Project detail view

- Name, tags, Ongoing toggle, hoped-for date, archive button.
- **Stage stepper:** horizontal (wrapping on phone) with the current stage highlighted, **+** between stages, **−** on each stage, tap to set current, controls to rename and reorder.
- Next step and notes (editable, saved on blur or with a Save button).
- Activity log with an "Add entry" box at the top, newest first.
- Links section (Linkwarden) with "Add link" and a snapshot control per link.

### 5.3 Settings

Ollama URL and model, Linkwarden URL, a read-only indicator of whether the API token and the Linkwarden token are set (the tokens themselves are set in the Dockge stack, see 7), and a data export button (see 9).

### 5.4 Archive view

A searchable list of archived projects with a Restore action and (UI only, with confirmation) Delete permanently.

## 6. REST API

- Base path `/api/v1`, JSON, authenticated with a bearer token (see 7). The web UI does not need a token.
- Documented with an OpenAPI schema (FastAPI provides this automatically; if Flask is used, the OpenAPI document must be produced by hand).
- No endpoint deletes a project, log entry, note or Linkwarden content. Deleting a project exists only as a web-UI action. (Removing a stage is a structural edit and is allowed.)

| Method and path | Purpose |
|---|---|
| `GET /projects` | List projects. Filters: `tag`, `archived`, `q` (search). Ordered by `sort_order` by default; `sort=last_activity` is also supported. Paginated (`limit`, `offset`) and returns `last_activity_at` for each project. |
| `POST /projects` | Create a project (name, optional tags, stages, current stage, next step, notes, ongoing, hoped-for date). |
| `GET /projects/{id}` | Get one project with stages and recent log. |
| `PATCH /projects/{id}` | Update name, tags, next step, notes, ongoing, hoped-for date, archived, linkwarden_ref. |
| `PUT /projects/{id}/stages` | Replace the stage list (and current stage). |
| `POST /projects/{id}/stages` | Insert a stage at a position. |
| `PATCH /projects/{id}/stages/{stage_id}` | Rename or move a stage. |
| `DELETE /projects/{id}/stages/{stage_id}` | Remove a stage (allowed: this only edits the project's structure, see 4.2). |
| `POST /projects/{id}/current-stage` | Set the current stage. |
| `GET /projects/{id}/log` | Read log entries. |
| `POST /projects/{id}/log` | Append a log entry (text, optional source). |
| `POST /projects/reorder` | Set manual order. |
| `GET /tags` | List tags in use. |
| `GET /projects/{id}/links` | Fetch linked Linkwarden bookmarks. |
| `POST /projects/{id}/links` | Create a bookmark in Linkwarden for this project. |
| `POST /projects/{id}/links/{link_id}/snapshot` | Ask Linkwarden to snapshot a link. |

Errors use standard HTTP status codes with a JSON body (`error`, `message`). Unknown project or stage returns 404; invalid input returns 422; a missing or wrong token returns 401.

Note: removing a stage is a structural edit and is permitted through the API and chat; "never delete" in this spec refers to projects, log entries, notes and Linkwarden content.

## 7. Security and safety

- No login on the web UI. The app must only be reachable on the LAN and through Tailscale; the deployment instructions must say not to port-forward it or put it behind a public reverse proxy.
- Tokens are set in the Dockge stack (the compose file or its `.env`), not generated or edited in the app. The API token is read from an environment variable (suggested name `API_TOKEN`) and the Linkwarden token from another (suggested name `LINKWARDEN_TOKEN`). To change or revoke a token, edit it in Dockge and redeploy the stack.
- Token values are never stored in the database, never logged, never returned by any API, and never shown in the UI. Settings shows only whether each token is set. API requests are checked against the configured token with a constant-time comparison. If `API_TOKEN` is not set, the API rejects all requests (the web UI still works).
- Input is validated and output is escaped to prevent XSS. Free text from the owner or the AI is treated as untrusted when rendered.
- The chat's tool set contains no delete action, and the server (not only the model) enforces this, so a model mistake or prompt injection cannot delete data.
- Text from Linkwarden bookmarks (titles, descriptions) is shown to the owner but must not be passed to the chat model as instructions. If bookmark content is given to the model as context, it is labeled as data.
- Back up the SQLite file before upgrading versions.

## 8. Technical requirements and approach

- **Runtime:** one Docker container. Python 3 with FastAPI (recommended, for the automatic OpenAPI schema and for streaming chat responses) or Flask. SQLite for storage.
- **Frontend:** served by the same app, responsive (CSS media queries), no separate build pipeline required. Server-rendered pages with light JavaScript are acceptable. (Assumption, see section 11.)
- **Persistence:** one SQLite database file and a small config file under a mounted volume (default `/data`, mapped to a folder in Unraid appdata). Use schema migrations from the first version.
- **Configuration:** environment variables, set in the Dockge stack, for port, data path, the API token, the Linkwarden token, and optional initial Ollama and Linkwarden URLs. Non-secret settings (Ollama URL and model, Linkwarden URL) can also be changed at runtime in Settings. Tokens are never editable in the app.
- **Single set of actions:** the web UI, REST API and chat all call one internal service layer, so behavior (validation, logging, source tagging) is identical.
- **Chat integration:** call Ollama's chat API with the tool definitions for the actions in 4.9; execute tool calls in the service layer; return results to the model; stream the final reply to the UI.
- **Linkwarden client:** a small module that wraps the API calls in 4.8, with timeouts and clear error handling.
- **Time:** timestamps stored in UTC, displayed in the browser's time zone.
- **Logging:** application logs to stdout for the Docker/Unraid log viewer.

## 9. Data, backup and export

- All data is in the SQLite file, so a backup is a copy of that file while the app is stopped, or a copy of a consistent snapshot made by the app.
- Settings offers an export (JSON) of projects, stages, notes and logs.
- Linkwarden is the source of truth for bookmarks; the tracker stores only the reference to the collection or tag.

## 10. Edge cases and error handling

- Removing the current stage: current stage moves to a neighbor (4.2). Removing the only stage is refused.
- Two projects with the same name: refused (non-archived). Restoring an archived project whose name is now taken prompts for a new name.
- Concurrent edits (web, chat and API at the same time): last write wins for editable fields; log entries are always appended, never lost. Use an `updated_at` check to warn if a project changed while the edit form was open.
- Chat requests that match more than one project: the AI asks which one.
- Chat or API log entries about a project that doesn't exist: refused with a clear message; nothing is created silently.
- Ollama down, slow, or model lacks tool support: chat error message with the reason; no partial writes.
- Linkwarden down, token invalid, collection deleted in Linkwarden: "Linkwarden unavailable" or "linked collection not found" message in the Links section; the link reference is kept so the owner can fix it.
- Very long notes or log text: accepted up to a sensible limit (for example 20,000 characters per field) with a clear error beyond it.
- Empty states: no projects, no tags, no log entries, no links each show a helpful empty message.
- Dragging on touch screens is unreliable, so move up/down buttons must exist as an alternative.

## 11. Assumptions (made by the interviewer; change any that are wrong)

1. The web UI has no login, because access is limited to the LAN and Tailscale.
2. Categories are free-form tags, not a fixed list.
3. "Priority or manual ordering" means manual ordering only, with no separate priority field. In addition, the owner can ask the AI what to work on (see 4.9); that is advice, and it changes the order only if the owner confirms.
4. The database is one SQLite file in the appdata folder.
5. Packaging is a Dockerfile plus a docker-compose file with Unraid-friendly settings (port, appdata path), deployed and configured through Dockge, including the tokens. An Unraid Community Apps template is optional.
6. Log entries record their source (`web`, `chat`, `api`).
7. Chat conversations are stored in the same SQLite file.
8. Only one tag filter chip is active at a time.
9. The Status column in the table is derived for display from the Ongoing flag and the stage name, and is not stored.
10. FastAPI and a no-build frontend are the recommended implementation choices.
11. Stage insert and remove are allowed through the API and chat (they are edits to the structure, not deleting data).
12. Maximum text field length of about 20,000 characters.

## 12. Acceptance criteria

1. The container starts on an Unraid server with the data folder mapped, and the web UI loads on the LAN and over Tailscale.
2. On a desktop-width screen the main screen shows the table with filter chips. On a phone-width screen it shows cards. Both show the same projects and respect the same filter.
3. A new project created manually gets the default five stages. The owner can insert a stage with **+**, remove one with **−**, and set the current stage in either direction, and the stage changes are recorded in the log.
4. The last stage of a project cannot be removed. Removing the current stage moves the current stage to a neighbor.
5. The owner can add log entries, edit next step and notes, add and remove tags, set Ongoing, set a hoped-for date, archive, and restore a project. No overdue or due styling exists anywhere.
6. Manual order can be changed by drag (desktop) and by move buttons (touch), and persists after reload.
7. An API client with a valid token can list projects, create a project, append a log entry, change a stage, and archive a project. A request without a token returns 401. No API endpoint deletes a project, log entry or note.
8. In the chat, "I got the jig table done today on the garage project" appends a log entry to the right project, and the chat shows what it did. If the project name is ambiguous the chat asks.
9. In the chat, "add a new project" starts a conversation to agree on stages and tags, shows a proposed project, and saves it only after the owner confirms.
10. A model-issued delete request is refused by the server even if the model tries one.
11. A project linked to a Linkwarden collection shows its bookmarks. The owner can add a link and trigger a snapshot. When Linkwarden is off or the token is wrong, a message appears and the rest of the page still works. The tracker never deletes anything in Linkwarden.
12. With Ollama stopped, the chat shows an error and the rest of the app works.
13. The data survives a container restart and an image update. Export returns valid JSON.
14. With at least 50 sample projects, asking the chat "what should I work on?" returns a short ranked list with a reason for each, using only data in the tracker. It does not change the order unless the owner confirms an offered reorder. Asking for a narrower list (for example "something in the garage under two hours") respects the request.
15. With at least 200 sample projects, the main screen search and filter chips stay responsive and the list loads without noticeable delay.

## 13. Testing and validation

- **Automated tests:** the service layer (stage insert/remove/current-stage rules, log append-only behavior, ordering, tag normalization, archive/restore, name uniqueness) and the API (auth, validation, status codes, no delete endpoints).
- **Chat tool tests:** feed the chat tool layer fixed tool calls and confirm the effects. Include a test that a delete call is rejected by the server.
- **Linkwarden tests:** use a mocked Linkwarden for unit tests, then a manual test against the owner's real instance (list, create, snapshot, failure cases).
- **Manual checks:** phone and desktop layouts, touch reordering with buttons, Tailscale access, restart persistence, and a test of the Ollama model's tool-calling reliability on real requests.

## 14. Suggested implementation steps

1. Project skeleton, Dockerfile, compose file, SQLite and migrations.
2. Service layer and data model (projects, stages, log, tags).
3. Web UI: list (table and cards), filter chips, detail view, stage stepper, log, notes, settings.
4. Ordering and archive view.
5. REST API with token auth and OpenAPI docs; tests.
6. Linkwarden client and the Links section.
7. Ollama chat panel with tool calling and the create-project confirmation flow.
8. Hardening: error states, export, backup notes, README with Unraid and Tailscale setup instructions.
9. Later, outside v1: hook up Home Assistant or another agent to the REST API.

## 15. Open issues and items to verify

- Confirm Linkwarden endpoint and query details against the installed version (4.8).
- Confirm which Ollama model supports tool calling well enough for project planning on the available GPU; the spec does not choose a model.
- Decide later whether the Status column should become an explicit stored field if the derived rule is not good enough.
- Priority suggestions rely only on the tracker's existing fields. If the suggestions are not good enough, consider optional fields such as effort or estimated size, or "why it matters" (not added for v1).
- Confirm whether a local model can give useful priority suggestions over a large list; the compact-summary approach in 4.9 is meant to keep this workable.
- Decide whether Linkwarden links should also be editable or removable from the tracker in a future version (excluded for now).
- The external agent (voice or Home Assistant) integration is deferred; the API is the interface it will use.
