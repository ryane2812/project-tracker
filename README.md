# Tasker

A small self-hosted app that keeps an easily updated list of everything you are working on and which stage each project is at. One Docker container (Flask + SQLite), a web app for desktop and phone, a token-protected REST API for outside agents, a built-in chat backed by your own Ollama, and Linkwarden integration.

The full requirements are in [SPEC.md](SPEC.md).

## What it does

- **Table on desktop, cards on phone**, with filter chips, search and your own manual order (drag rows, or use the up/down buttons).
- **Per-project steps.** Each project is a step-by-step list. Tap a step's number to make it current (forwards or backwards); tap the step to open its own checklist of tasks and its own notes. Add, rename, move or remove steps. Ticking a task adds a line to the activity log. New projects start with Idea, Planning, In Progress, Blocked/Waiting, Done.
- **Notes**: a next step, a notes box, and an append-only dated activity log.
- **Ongoing** flag, **archive**, optional soft **hoped-for date** (never shown as due or overdue).
- **Chat** (Chat button): talk to your Ollama model. It can add log entries ("I got the jig table done today"), change stages, edit notes, suggest tags, and help you decide what to work on. New projects and re-orderings are only proposed; nothing is saved until you press Confirm. The chat cannot delete anything.
- **Photo of notes.** In the chat, tap the camera button and pick a picture of handwritten or printed notes. A vision model in Ollama reads it (set it in Settings under "Vision model"; leave empty to use the chat model, which then must also see images, for example a qwen-vl, gemma3 or llama3.2-vision model). The chat then works out whether the notes are a new project or belong to an existing one and shows a proposal (new steps and tasks, step notes, a next step, project notes). Nothing is saved until you press Confirm, and pictures are never stored.
- **Linkwarden**: link a project to a Linkwarden collection or tag, see its bookmarks live, add a link, ask Linkwarden to snapshot one. The tracker never deletes anything in Linkwarden.
- **Import / export** (Settings): export everything as JSON, or import projects from a JSON file. Import only adds projects; a project whose name is already in use is skipped and reported.
- **REST API** at `/api/v1` (OpenAPI summary at `/api/v1/openapi.json`) for Home Assistant or other agents. It cannot delete projects, log entries or notes.

## Install with Dockge on Unraid

1. Create a Dockge stack named `project-tracker` and paste in `compose.yaml`. It uses the image `ghcr.io/ryane2812/project-tracker:latest`, which GitHub builds on every push to `main` (see `.github/workflows/image.yml`). The package must be public so Dockge can pull it without logging in: after the first build, open the repo's Packages, then Package settings, then Change visibility.
2. In Dockge, open the stack and set the values from `.env.example` in its `.env`:
   - `API_TOKEN` and `LINKWARDEN_TOKEN` (tokens live **only** here; the app never stores or shows them),
   - `LINKWARDEN_URL`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` (starting values; the address, model and key can be changed later in Settings > AI model),
   - `APPDATA_PATH` if you do not want `/mnt/user/appdata/project-tracker`.
3. Deploy. Updates happen by themselves: the stack includes a Watchtower that pulls each new build within about 5 minutes (put a long random `WATCHTOWER_TOKEN` in the stack's .env box). Settings > Updates > Update now checks immediately. Open `http://<server>:8080` on your LAN, or over Tailscale.
4. Open **Settings** to check that both tokens show as "set".

Do not port-forward this app or put it behind a public reverse proxy. It is meant to be reached only from your LAN and Tailscale. The web password (below) is optional and off until you set it.

### Web password

Settings > Web password locks the page and all its data; each device stays signed in for 30 days. The REST API and Claude connector keep using their tokens. Forgotten password: open the container console and run `python -m app.auth reset`.

### Work / Home and work Claude

Every project is in the Home or Work list (switch at the top; each browser remembers its choice). To let Claude on a work computer in:

1. Set a web password.
2. Add `WORK_CLAUDE_TOKEN` to the stack (the `compose.yaml` line and a value in `.env`), then redeploy.
3. In the Tailscale admin console, allow the work computer to reach only Tasker's port on the server. Check the other rules do not already allow more.
4. On the work computer, install Tailscale and Node.js, then use Settings > Work Claude > Copy work Claude setup.

Work Claude sees Work projects plus Home projects ticked "Share with work Claude". Never put confidential company details in Tasker.

### Linkwarden token

In Linkwarden create an API access token (Settings, Access Tokens) and put it in `LINKWARDEN_TOKEN`. To link a project, open it and use "Link to Linkwarden".

### AI model

The chat uses any OpenAI-compatible server: Ollama (`http://HOST:11434/v1`), LM Studio (`http://HOST:1234/v1`) or Hermes Agent (`http://HOST:8642/v1`). It needs a model that supports **tool calling**. `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY` are only defaults: Settings > AI model overrides them, with presets, a model list, an optional write-only key and a Test connection button. The older `OLLAMA_URL` and `OLLAMA_MODEL` still work as defaults.

## Backups

All data is the single SQLite file `tracker.db` in your appdata folder. Stop the container and copy the file (and `tracker.db-wal`/`tracker.db-shm` if they exist). Settings has an "Export everything (JSON)" button too.

## Using the API

```bash
curl -H "Authorization: Bearer $API_TOKEN" http://server:8080/api/v1/projects
curl -X POST -H "Authorization: Bearer $API_TOKEN" -H "Content-Type: application/json" \
  -d '{"text": "Finished the jig table"}' http://server:8080/api/v1/projects/1/log
```

Main endpoints: `GET/POST /projects`, `GET/PATCH /projects/{id}`, `PUT/POST /projects/{id}/stages`, `PATCH/DELETE /projects/{id}/stages/{stage_id}`, `POST /projects/{id}/stages/{stage_id}/tasks`, `PATCH /projects/{id}/tasks/{task_id}`, `POST /projects/{id}/current-stage`, `GET/POST /projects/{id}/log`, `POST /projects/reorder`, `GET /tags`, and the Linkwarden links routes. If `API_TOKEN` is empty the API rejects every request.

## Development

```bash
pip install -r requirements-dev.txt
DATA_DIR=./data python -m flask --app wsgi run --port 8080   # or: gunicorn wsgi:application
python -m pytest
```

## Notes on this first version

- It uses Flask (the spec allows Flask or FastAPI). The OpenAPI document is a hand-written summary.
- Chat replies arrive when the model finishes (they are not streamed word by word yet).
- The Linkwarden calls follow its public API documentation and have only been tested against a mock. Check them against your Linkwarden version (list collections/tags/links, create link, snapshot) before relying on them.


## Mic button (local speech-to-text)

The chat's mic button records your voice in the browser and the app sends it to a local Whisper server, so nothing goes to Google or any cloud.

1. Add `speech/compose.yaml` as a new Dockge stack (it runs Speaches, an OpenAI-compatible Whisper server). Create the data folder first: `mkdir -p /mnt/user/appdata/speaches && chown -R 1000:1000 /mnt/user/appdata/speaches`.
2. Speaches does not download models by itself. Install one once: `curl -X POST http://SERVER-IP:8000/v1/models/Systran/faster-whisper-small`.
3. In this app's Settings, set **Speech-to-text server** to `http://SERVER-IP:8000` and keep the model name above.
4. Browsers only allow the microphone on a secure page. Open the app over https (for example `tailscale serve --bg 6680` on the server, then use the `https://...ts.net` address) or the mic button will say so.

For a Home Assistant voice assistant later, add the Wyoming containers (`rhasspy/wyoming-whisper` on port 10300, `rhasspy/wyoming-piper` on 10200 and `rhasspy/wyoming-openwakeword` on 10400); Home Assistant talks to those, while this app and Open WebUI use Speaches.


## Status updates from other AIs

Settings has a "Status updates from your AIs" box. Copy the AI instructions (`app/ai_instructions.md`) into any assistant once (a Claude Project's instructions, an Open WebUI knowledge collection, and so on). When you say "update the tracker", it answers with a JSON block; paste that into Settings and press Apply. "Copy my project list" gives the AI your exact project, step and task names so it can match them. The same update can be sent to `POST /api/v1/status` with the bearer token (for Home Assistant or an agent). Updates only add things and move forward: log entry, current step, next step, new tasks, step notes, new steps, ticked tasks and tags. They never delete or rewrite, and an unknown project is only created when the update includes its steps.
