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

On a first run in a fresh worktree it also installs the frontend's dependencies.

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
- a calendar with three events, in the days after the calendar was first seeded (a
  re-seed leaves a populated calendar alone, so they age into the past)
- three memories, one of them the operator's timezone
- one scheduled task, disabled
- a password vault with two made-up entries (passphrase `fixture-vault`)

The instance runs in `Europe/Madrid` whatever the host's zone (`DEV_TIMEZONE` in
`devkit/instance.py`), the zone its timezone memory names.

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

To see how the platform copes with a slow or easily overloaded server, give the stub a
speed. This one writes 40 tokens a second, serves one request well, and does a tenth of
that work once it has two:

```bash
curl -X POST http://127.0.0.1:{{stub_port}}/_stub/load -H 'content-type: application/json' \
  -d '{"tokens_per_s": 40, "good_at": 1, "beyond": 0.1}'
curl http://127.0.0.1:{{stub_port}}/_stub/load       # requests open now, and the most at once
```

The backend's log names each change of the level it learns (`model server …: level 1 -> 2`).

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
export HEPH_DEV_EMBED_BASE_URL=…    # optional; its own server, when it has one
```

An instance already seeded against the stub keeps its bindings until `up --reseed`.

## Measuring the platform

`evals/suite/` drives the instance the way the operator does, through everyday scenarios
grouped by use: chat, rapport, build, desk (calendar, mail, routines, skills), memory,
control (plans, steering, refusals, put-back), untrusted content, delegation, research and
model routing. One run yields one scorecard with two scores out of 100, **Function** and
**Voice**, and the invariants that are never averaged into either.

```bash
uv run python dev_instance.py up --detach --reseed       # the seed adds the fixture mailbox
uv run python -m evals.suite.run --tier smoke --label plumbing    # free, on the stub

uv run python dev_instance.py up --detach --with-vm
uv run python -m evals.suite.run --tier core --models claude-sonnet-5-5 \
    --provider anthropic --profile lived-in --samples 2
```

- **Tiers.** `smoke` runs the scenarios that carry a stub script and proves the pipeline.
  `core`, the default, needs a model and the VM. `full` adds what can't be made
  deterministic: the live web, the browser, and routing between two models (`--local` and
  `--hosted` name them; on the stub the run adds a second stub endpoint, `stub-local`; a
  hosted-only run can pass `--local "eval anthropic/<another model>"`).
- **What a run may do.** Work inside the agent's computer is approved. An exit is refused
  unless the scenario allows it, so a run can't send mail or write a calendar it wasn't
  written to. Mail goes to the seed's file mailbox (`devkit/seed/mail.py`), which reaches
  no server.
- **Between samples.** What a sample added (memories, calendar events, uploads, drafts,
  routines, workflows, Knowledge Base folders) is deleted after it, and the memory folder is
  put back byte for byte, the agent's `MEMORY.md` included. A run refuses to start while a
  `MEMORY.md` an earlier run left is on the instance. Every thread a sample made is deleted
  once it is scored. The mailbox forgets what was sent, read, flagged or deleted before each
  scenario that needs it.
- **Keys.** `--provider anthropic` adds a temporary endpoint keyed from the environment or
  `backend/evals/.env`. Start the instance with `HEPHAESTUS_ANTHROPIC_CACHE_TTL=5m` first;
  each run writes its cost to `cost.md`.
- **Skipped scenarios** are listed in the transcript header with what they needed: the VM,
  an embedding model (`HEPH_DEV_EMBED_MODEL`), the mailbox or the vault (`--reseed`).

Runs go to `evals/suite/runs/<label>/<letter>/`. Grade a group with
`.claude/workflows/eval-grade.js` (args `{backend, group, runs, date}`): a Sonnet first
pass by `GRADING.md`, an Opus review by `REVIEW.md`, a calibration pass, then the issues
and the scorecards. Then:

```bash
uv run python -m evals.suite.scorecard <group>          # each run's scorecard.md
uv run python -m evals.suite.compare <group>            # the group's runs side by side
uv run python -m evals.suite.history                    # every graded run, oldest first
uv run python -m evals.suite.baseline set <group>/A     # make a run the baseline
```

`compare` refuses two runs that measured different things (suite version, scenario set,
rubric, tier or profile); `--common` compares over the scenarios both measured in the same
form. The baseline is a committed file, `evals/suite/baseline.json`, because run
directories are not; every later scorecard shows its change from it.

The issues step writes the group's `issues.md` and merges it into the tracked backlog,
`evals/suite/backlog.json`, rendered as `ISSUES.md`. Mark a fix with
`issues set H-004 unconfirmed --note "…"`: the next run that covers the issue's scenarios
settles it as `fixed`, or as `regressed` if it recurs.

A trial runs the same scenarios with one registered prohibition removed, replaced or added
(a file in `evals/suite/variants/`, `docs/voice.md` §16), each arm under its own blind
letter:

```bash
uv run python -m evals.suite.run --only <scenario> --samples 3 --arms base <variant>
uv run python -m evals.suite.compare <group>
```

The run writes each arm's rewrites to `<instance root>/prompt-variant.json`, which the
backend reads on every request. `compare` marks an arm invalid when its edit never reached
the model.

Two component benches sit outside the baseline, in `evals/bench/`: whether the embeddings
beat keyword retrieval and help an agent, and whether a Claude thread caches across turns.
`uv run pytest evals/bench -n0` runs them against the endpoints named in `HEPH_EVAL_*`,
and skips each one whose endpoint isn't set.

`devkit/search_probe.py` measures web search: which SearXNG engines answer a fixed set of
24 queries, and how many distinct sites the hits span. It needs the instance up with
`--with-vm`, and talks to SearXNG directly, so it measures engines rather than the backend's
pacing. SearXNG's port is published by the worktree's `smol-vmm` process (`lsof -iTCP
-sTCP:LISTEN -p <pid>`; it is the one whose `/config` answers). Every query leaves from this
machine's IP, which the operator's instance shares, so keep the default 2s `--delay` and
never point it at the operator's instance.

```bash
uv run python -m devkit.search_probe --url http://127.0.0.1:<port>
uv run python -m devkit.search_probe --url ... --per-engine bing,mojeek --limit 8
```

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
