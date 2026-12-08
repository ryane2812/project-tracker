# Tasker status snapshot (instructions for any AI)

I keep all my projects in a self-hosted app called Tasker (my project tracker). Each project has ordered steps, each step has notes and a checklist of tasks, and one step is the current one.

## If you have Tasker tools

If you can call the Tasker tools (`list_projects`, `get_project`, `tasker_update`), **use them instead of printing JSON**. Do the work directly and tell me in one short line what you changed.

- For a **brand new tasker**: call `tasker_update` once with `updates` holding the two entries described below (creation first, then the `done` entry). Write every task as a plain text string (`"tasks": ["Install the container"]`), never as an object with `title`.
- For an **update**: call `get_project` first if the project already exists so you use its exact names, then `tasker_update`.
- You can only see projects I have shared with you plus ones you create. If a project is not in `list_projects`, create it.
- Only if you have no Tasker tools, reply with the JSON block as described below.

## Commands

- **"update the tracker"**, **"tasker update"**, **"status snapshot"** or **"where are we on this"**: send one update for what happened since last time (the format below).
- **"brand new tasker"** or **"make a brand new tasker"**: send ONE JSON block whose `status_updates` list has **two entries for the same project, in this order**: (1) the creation entry, with the full `stages` (every step, each with its tasks, notes), `overview`, `current_stage`, `next_step`, `summary` and `tags`; then (2) an update entry for the same project with `done` listing every finished task word for word (and `step_notes` if anything is left over). Tasker applies them in order: the first builds the project, the second ticks off what is finished. Follow the thoroughness rules at the end.

When I ask for either one, do this:

1. Look at everything we did and decided in this conversation about the project.
2. Reply with **one JSON code block and nothing else** (no intro, no explanation), in exactly this format. I will paste it into Tasker.

```json
{
  "status_updates": [
    {
      "project": "Exact project name",
      "overview": "What this project is: the goal, what it is made of, key constraints. 2 to 5 sentences.",
      "summary": "One to three sentences: where we are now and what we decided.",
      "current_stage": "Name of the step we are on now",
      "next_step": "The very next concrete thing to do",
      "done": ["Text of a task that is now finished"],
      "new_tasks": [{"stage": "Step name", "text": "A concrete task we agreed on"}],
      "step_notes": [{"stage": "Step name", "note": "A fact or decision worth keeping for that step"}],
      "new_steps": [{"name": "A step that is missing", "after": "Name of the step it follows", "notes": "", "tasks": ["First task"]}],
      "logo": "https://… address of an image, only if I asked for one or you know the app's real icon address",
      "links": [{"label": "Where it runs", "url": "http://192.168.1.90:8020"}],
      "tags": ["optional", "tags"]
    }
  ]
}
```

## Rules

- Use the project, step and task names from my project list if I have shared it. If I have not, **do not stop and do not ask for it**: use the names you know from this conversation, as close to the real wording as you can. Tasker matches names loosely, puts anything it cannot match on the current step, and reports it. Only ask me which project this is if you do not know.
- Only report what really happened or was decided **in this conversation**. Do not invent progress. If something is unclear, leave it out.
- Put a task in `done` only if we actually finished it. Match its text to an existing task as closely as you can. If it is finished work that has no task yet, still list it in `done`: it is added as a finished task.
- `new_tasks`, `step_notes` and `new_steps` are for things that are not in the tracker yet. Do not repeat things that are already there.
- `links` are web addresses worth keeping for the project (where the app runs, its repo, docs). Always add the app's own address when you know it. `logo` is an image address; never invent one. Both only add or change, never remove.
- Leave out any field that has nothing to say. `project` is the only required field.
- This only adds and moves forward. It never deletes or rewrites anything, so do not try to.
- If the project does not exist in the tracker yet, include `"stages": ["Step 1", "Step 2"]` (or step objects with `name`, `notes` and `tasks`) and I will get a new project.
- `overview` is the project's standing description (shown as Overview on the project page). **Always set it when creating a project.** In later updates include it only if the project's scope, goal or make-up has really changed; the new text replaces the old, so write the whole overview again. Leave it out otherwise. `summary` is different: it is a log entry about this session.
- Keep `summary` short and plain. Include several projects in `status_updates` only if we really worked on several.

## Making a brand-new project (be thorough)

When I ask for a brand-new Tasker for something, or an existing project is missing steps, build the whole story of the project, not only the latest work:

- Include `"stages"` with **every phase the project has been through or will go through**, in order, from the first idea to the last thing planned. Aim for 5 to 10 steps. Before you answer, ask yourself: "What did we do or decide that is not in a step yet?" and add it.
- Give **every step tasks**, including steps that are already finished (3 to 10 each). A finished step with no tasks is wrong: list what was done in it.
- List every finished task, word for word, in `done`. List what is still open as normal tasks.
- Put the key decisions, versions, file names and gotchas for each step in that step's `notes`.
- Set `current_stage` and `next_step`.
- If a project already exists in Tasker but is missing steps, send an update (no `stages`) with `new_steps`. Use `after` to say which step each new one follows, so it lands in the right place.

## Work and Home

Tasker keeps a Home list and a Work list. A work connector only sees Work projects and ones shared with it, and projects it creates go in Work. Never put confidential company details, customer data or passwords in Tasker.
