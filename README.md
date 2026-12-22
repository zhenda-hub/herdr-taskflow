# herdr-taskflow

English | [简体中文](README.zh-CN.md)

**Multi-agent task orchestration for Herdr.**

## Philosophy: one task in, fan out, one report out

```
Manager  →  workers  →  Manager report
```

1. **Task**: the Manager tab takes one task and picks the workers/agents.
2. **Fan out**: each worker runs in its own tab, with its own working folder.
3. **Report**: the Manager collects all outputs and writes `report.md`.

## Two ways to use subagents

**1. Compete for quality (what this project does)** — the same task goes to several *different* agents.

```
same task → Claude Code, Codex, OpenCode, pi, DeepSeek Harness ...
```

Each agent works in its own isolated environment — either its own **workspace** folder or its own **git worktree** of a Git project you specify. The Manager compares the results by worker name, picks a winner, and writes a report for the user to decide. Good for new projects, architecture, research, and code review.

**2. Parallel for speed (not this project's focus)** — different tasks go to several *same-kind* agents, each in its own worktree. Many coding agents already do this natively, so herdr-taskflow does not try to replace it.

herdr-taskflow focuses on #1: mixing different agents as competing workers, each in its own tab with its own working folder and outputs, with the Manager collecting and reporting. Works with Claude Code, Codex, OpenCode, pi, DeepSeek Harness, or any herdr-recognized agent.

Python stdlib only.

## Quick start

Install:

```bash
herdr plugin install zhenda-hub/herdr-taskflow
```

Add shortcuts to herdr `config.toml` (Windows: `%APPDATA%\herdr\config.toml`, Linux/macOS: `~/.config/herdr/config.toml`):

```toml
[[keys.command]]
key = "prefix+m"
type = "plugin_action"
command = "zhenda.taskflow.start-manager"
description = "Start Manager tab"

[[keys.command]]
key = "prefix+e"
type = "plugin_action"
command = "zhenda.taskflow.end-task"
description = "End task"
```

Run `herdr server reload-config`. `prefix` defaults to `ctrl+b`.

CLI equivalent:

```bash
herdr plugin action invoke zhenda.taskflow.start-manager
herdr plugin action invoke zhenda.taskflow.end-task
```

## Usage

1. Press `ctrl+b` then `m` to open a `Manager` tab (one Manager per session; open another session for parallel tasks).
2. Answer the Manager's questions in order: new or follow-up project (if follow-up, give the Git project path), the task, isolation mode (workspace or worktree), and which agents to use.
3. The Manager lists its plan for your confirmation first, then:
   - create `~/herdr-tasks/<task-name>-<YYYYMMDDHHMM>/`
   - write a shared brief in `task.md`
   - create one tab per worker, each with its own working dir `workers/<worker>/` (in worktree mode this folder is the git worktree)
   - have all workers write a plan first (`plan.md`) for you to review
   - if you have feedback, revise plans until you approve; only then execute and collect `result.md`
   - compare the outputs by worker name, pick a winner, and write `report.md`
4. Check the results:
   - report: `~/herdr-tasks/<task>/report.md`
   - worker plans/results: `workers/<worker>/.taskflow/plan.md`, `workers/<worker>/.taskflow/result.md`
   - `report.md` is for reference only — **you make the final decision**.
5. Press `ctrl+b` then `e` to end the task: worker tabs are closed, outputs are kept.

Isolation modes: **workspace** (each worker has its own folder) or **worktree** (you specify a Git project; each worker's `workers/<worker>/` folder is a git worktree on branch `taskflow/<task>/<worker>`). Good first use cases: new projects, architecture, research, and code review competition. The Manager prompt is auto-selected by system locale (Chinese locale → `manager.md`, otherwise `manager.en.md`); set `TASKFLOW_LANG=zh` or `en` to override.

## Screenshots

A real run: one task, four different agents competing (3D seaside amusement park).

**1. Give the Manager one task and the worker agents**

![Task request](docs/screenshots/01-task-request.png)

**2. Manager and four worker tabs in Herdr**

![Agents tabs](docs/screenshots/02-agents-tabs.png)

**3. Workers write plans first; Manager summarizes them for approval**

![Plans summary](docs/screenshots/03-plans-summary.png)

**4. User approves the plans**

![User approval](docs/screenshots/04-user-approval.png)

**5. Manager dispatches the shared brief to all workers**

![Execution dispatch](docs/screenshots/05-execution-dispatch.png)

**6. Manager polls progress and worker status while they run**

![Progress polling](docs/screenshots/06-progress-polling.png)

**7. All results collected; Manager compares by worker name**

![Report comparison](docs/screenshots/07-report-compare.png)

**8. Manager writes `report.md` — reference only; the user makes the final decision**

![Report update](docs/screenshots/08-report-update.png)

## Multiple sessions

Herdr supports multiple named sessions (each with its own server, socket, tabs, and agents). Check the current one with `herdr status server` / `herdr session list`.

Open a new one in a new terminal window:

```powershell
herdr --session <name>
```

- `herdr session list` — list sessions
- `herdr session attach <name>` — attach to an existing session
- `herdr session stop <name>` — stop a session
- `herdr --session <name> server` — headless server only

herdr-taskflow allows **one Manager per session**. For parallel tasks, open another session; each session has its own Manager, workers, and current task.

## Config

`config.json` in the plugin root:

```json
{
  "rounds": 3,
  "output_dir": "~/herdr-tasks"
}
```

- `rounds`: default rounds for the optional group chat relay.
- `output_dir`: task output root.

## Output

```
~/herdr-tasks/
├── .current-task
└── <task-name>-<YYYYMMDDHHMM>/
    ├── task.md
    ├── meta.json              # status, isolation, repo/base, worker tab/worktree bindings
    ├── report.md
    └── workers/
        ├── w-claude/          # worker's working dir (worktree mode: a git worktree)
        │   └── .taskflow/     # non-git artifacts
        │       ├── plan.md
        │       ├── result.md
        │       └── screenshots/logs ...
        └── w-codex/
            └── .taskflow/
                ├── plan.md
                └── result.md
```

In both modes the worker's cwd is `workers/<worker>/`, and all non-git artifacts (`plan.md`, `result.md`, screenshots, logs) go into `workers/<worker>/.taskflow/`. In worktree mode `.taskflow/` is automatically added to git exclude so git status stays clean. Task commands:

```bash
python groupchat.py task new "<task name>" [--isolation workspace|worktree] [--repo <git-path> --base <commit/branch/tag>]
python groupchat.py task worktree <task> <worker>   # worktree mode: create and print the worktree path
python groupchat.py task bind <task> <worker> <tab_id> <pane_id> <agent>
python groupchat.py task list
python groupchat.py task rm <task-dir-name>         # also removes task-created worktrees and branches
```

## Group chat (optional)

`roster.json` defines `speakers` and `observers` (name + pane id). Each round, every speaker writes one line to `outbox/<name>.txt`; observers only read.

```bash
python groupchat.py init
python groupchat.py post "hello"
python groupchat.py round
python groupchat.py log -n 20
python groupchat.py status
```

## License

MIT
