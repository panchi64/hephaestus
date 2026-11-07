# The dev instance

A second, disposable Hephaestus you can run, drive and break: its own data directory, its
own ports, its own VMs, and a scripted model behind it. Nothing it does touches
the operator's workspace.

It exists because the test suite proves behaviour and cannot show a change working. A
picker, a card, a layout, a flow — those are either seen in the running product or taken
on trust, and the only other running instance holds someone's real conversations and
credentials.

> **This file is the source of truth for the agent-facing copies.** `.claude/` is
> gitignored on purpose, so it doesn't travel to a new clone or a new git worktree.
> `dev_instance.py up` materializes the launch config and the project skill from this file
> on every run (`backend/devkit/surfaces.py`). Edit the recipe here, not in the generated
> copies.

## Running the app to see a change

To see a change working in the real product — or to screenshot a surface, or to check a
flow end to end — bring up the isolated dev instance:

```bash
cd backend && uv run python dev_instance.py up --detach
```

It is safe to run twice; it fills in whatever is not already running, seeds the workspace
on first use, and prints the URLs. Then `preview_start 'hephaestus-dev'` opens it in the
browser pane. Ports differ per worktree — read them from
`uv run python dev_instance.py status --json`, never assume them.

This instance is **not** the operator's: separate data directory, separate ports,
separate VMs, a stub model. Nothing in it is real, and breaking it costs nothing.

## Getting it running

```bash
cd backend
uv run python dev_instance.py up --detach     # start everything, seed on first use
uv run python dev_instance.py status --json   # ports, URLs, what is running
uv run python dev_instance.py stop            # stop what `up` started
```

`up` **converges**: it looks at what is already listening and starts only the gaps, so
running it again is safe and cheap. Without `--detach` it stays in the foreground and
Ctrl-C takes the services down with it.

On a first run in a fresh worktree it also installs the frontend's dependencies and warms
vite's dependency optimizer, so the first page you open is the app and not a blank screen.

## Looking at it

```
preview_start 'hephaestus-dev'      # opens the browser pane at this worktree's frontend
```

Then `read_page`, `find`, `computer` (click, type, screenshot) as usual, and
`read_console_messages` / `read_network_requests` when something does not render — a CORS
or 401 problem shows up there immediately and nowhere else.

There is **no login screen** by default: auth is off and the vault is unlocked at boot, so
navigating lands you in the app. Use `up --auth` when the login and setup screens are
themselves what you are working on; the password is in `status --json`.

## What is in it

Seeded on first use, and re-seeded automatically whenever the fixture pack or the database
schema changes:

- a model endpoint bound to every role, pointed at the stub
- two conversations, one of which called a tool
- a calendar with three upcoming events
- three memories
- one scheduled task, disabled

Data persists between sessions, so a scenario you build up in one is still there in the
next. It is encrypted like the operator's: `app.db` is a SQLCipher file and scratch,
plugin source and the browser profile sit in an encrypted volume mounted at
`<data dir>/volume` while the backend runs (a sparse bundle on macOS; on Linux, install
`gocryptfs` and `fuse3` first). Read them through the API, not from disk. `reset --yes`
unmounts the volume and wipes the workspace; the next `up` re-seeds it.

## The model

By default a scripted stub on its own port — deterministic, free, offline, and able to do
things a real endpoint will not: fail on demand, take four seconds, call a tool you name.

```bash
# make it say something, call a tool, stall, or fail
curl -X POST http://127.0.0.1:{{stub_port}}/_stub/script -H 'content-type: application/json' -d '[
  {"match": "weather", "text": "It is raining."},
  {"match": "add", "tool_calls": [{"name": "calculator", "arguments": "{\"a\": 2}"}]},
  {"match": "slow", "text": "eventually", "latency_s": 4},
  {"match": "drip", "text": "one word at a time", "chunk_delay_s": 0.05},
  {"match": "boom", "status": 500, "error": "upstream exploded"}
]'

curl http://127.0.0.1:{{stub_port}}/_stub/requests   # what the agent actually sent
curl -X POST http://127.0.0.1:{{stub_port}}/_stub/reset
```

Two rules worth knowing before you script one:

- Scenarios match on the **last user message**, not on a call index — an agent turn is a
  loop, so a script keyed by call count says different things depending on how many tools
  the agent chose to call.
- A scenario with `tool_calls` is only given to a request that **offered** tools. One user
  message produces several requests, and the auto-titler beside the turn carries the same
  last user message. Set `"needs_tools": false` for a reply aimed at the titler.

To use a real model instead, name one before `up` — the stub is then not started at all:

```bash
export HEPH_DEV_CHAT_BASE_URL=http://127.0.0.1:1234/v1
export HEPH_DEV_CHAT_MODEL=your-model
export HEPH_DEV_CHAT_KEY=…          # optional; a local engine usually needs none
export HEPH_DEV_EMBED_MODEL=…       # optional; an embedding model on the same server
```

An instance already seeded against the stub keeps its bindings until `up --reseed`.

## Measuring task success

`evals/tasks/` runs real tasks through a live dev instance and records how each one ended:

```bash
uv run python dev_instance.py up --detach --with-vm --reseed   # with HEPH_DEV_CHAT_* set
uv run python -m evals.tasks.runner                  # or --only build-primes admin-routine
```

Each task is a new thread at the default permission level. Parked approvals are answered
by the task's policy, and questions are answered with "use your best judgement". Results
go to `evals/tasks/results/<label>.jsonl`, with a markdown summary of outcomes and causes
beside it. Tasks that need the VM are skipped without `--with-vm`.

## Measuring harness behaviour

`evals/harness/` drives the platform the way the operator does: the main agent's answers
and memory, tool use, delegation, sub-agent intercommunication and behaviour, model
routing, problem solving, and operator flow (steering, cancelling, approvals, plan mode).
Each scenario is scored by deterministic checks, then graded:

```bash
uv run python -m evals.harness.run --label plumbing     # on the stub: scripted scenarios only
uv run python -m evals.harness.run --local lmstudio/qwen3-30b --hosted anthropic/claude-sonnet-5-5
```

On the stub only the scenarios with `stub` replies run, and the run adds a second stub
endpoint, `stub-local`, for them to route to. On a real model, `--local` and `--hosted`
name the two models the routing scenarios choose between. Every endpoint the run touches
sits behind a recording proxy, so the transcript shows which model each agent ran on.

Runs go to `evals/harness/runs/<label>/`. Grade them with `.claude/workflows/eval-grade.js`
(args `{suite: "harness", backend, group, runs, date}`), the same Sonnet-then-Opus
pipeline the voice suite uses. Its last step runs `python -m evals.harness.issues <group>`,
which writes the group's `issues.md` and merges it into the tracked backlog,
`evals/harness/backlog.json`, rendered as `ISSUES.md`. Mark an issue fixed with
`issues set H-004 fixed --note "…"`; a fixed issue that recurs comes back as `regressed`.

A trial runs the same scenarios with one registered prohibition removed, replaced or added
(`evals/harness/variants/`, `docs/voice.md` §16), each arm under its own blind letter:

```bash
uv run python -m evals.harness.run --only <scenario> --samples 3 --arms base <variant>
uv run python -m evals.harness.compare <group>
```

The harness writes each arm's rewrites to `<instance root>/prompt-variant.json`, which the
backend reads on every request; an instance started before the variable existed needs a
`stop` and `up` once. `compare` marks an arm invalid when its edit never reached the model.

## The VMs, and why they are off

The VMs — the per-conversation machines behind the shell and `code_execute`, and the
services machine behind SearXNG and the web-fetch browser — do not run by default: they
cost an image build, memory and boot time that most visual checks never need. The file
tools work on host folders and need no VM. `up --with-vm` turns the VMs on. The guest
image is built under this instance's own data dir, at `<data dir>/vm/images/<hash>/image.tar`;
to skip the first build, point `HEPHAESTUS_VM_IMAGE` at an `image.tar` another instance
already built.

After changing `vm/build_image.sh` or how machines run commands, check the guest contract
in a real machine: who commands run as, who owns what they write, git in a checkout and in
worktrees, and that the agent has no root beyond `apt-install`. Every other VM test runs
on fakes.

```bash
HEPHAESTUS_VM_LIVE_IMAGES=<data dir>/vm/images uv run pytest tests/test_vm_guest_live.py -n0
```

## When something is wrong

```bash
uv run python dev_instance.py status --json
tail -f ~/.hephaestus/dev/<worktree>/logs/backend.log    # also stub.log, frontend.log
```

Everything lives under `~/.hephaestus/dev/<worktree>/` — data, worktrees, logs, and the
`instance.json` recording the ports and the vault passphrase. Deleting that directory
forgets the instance entirely; the next `up` builds a new one.

## Running `alembic` by hand

The CLI holds no key, so it refuses any encrypted database, the live one and a dev
instance's alike; both migrate at unlock. Point `HEPHAESTUS_DB_URL` at an unencrypted
scratch file to generate or test a revision.

## What it is not

Not a place to point at real data. `HEPHAESTUS_DATA_DIR` and the rest are set by the
launcher for exactly this reason: an instance aimed at the operator's data directory would
seed fixtures into their workspace and boot a second VM over their state.
