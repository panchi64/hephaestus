# 40 — Tools and toolsets

> Detail for Pillar III of the [architecture README](./README.md): what the agent's computer is, which tools a run sees, where the boundary sits, and what asks the operator.

---

## 1. One computer, and exits that ask

The agent has one computer: a per-conversation Linux VM that mounts the folders of its home. Everything it does inside runs without asking and can be put back. Only acts that leave it ask: acting as the operator somewhere they are signed in, writing to their calendar or mail, changing settings, reading the vault, reaching a new host, sending data out.

Safety comes from the boundary, not from judging each act:

- **Containment.** No root in the guest, no host shell, no secrets or credentials inside, nested `.git` repositories moved out.
- **Reversibility.** Every turn's changes to projects, memory and drafts are checkpointed outside every mount, and a turn can be put back.
- **Exits.** One classification of every tool (`services/exits.py`), plus an egress gate that lets reads through and stops uploads.

---

## 2. Tools are adapters over capabilities

A tool in `tools/` validates its arguments (Pydantic AI does this), reaches a capability through `RunContext.deps`, and shapes the result. The work lives in `services/`, where a route reaches the same capability directly.

- **A failed call is never a success.** A tool returns data only when it succeeded, with no `ok` flag or per-verb boolean. Input the model can correct raises `ModelRetry`. A missing capability, a policy refusal or a domain failure raises `ToolFailed` built in `tools/failures.py` (`error[unavailable]`, `error[refused]` or a plain `error:`). An operator or level denial reads `error[denied]:` (`core/diagnostics.py:render_denial`), with the operator's words on their own line.
- **Tools reach the run, not globals.** `RunDeps` (`tools/deps.py`) carries the `Run`, the owner, the thread's project, worktree and level, and the capability container.

Each tool's description is its manual: when to use it, its limits, what it refuses. The system prompt keeps principles; the how-to lives on the tool (`tools/describe.py` rewrites harness tools' descriptions, and our own tools carry theirs in their docstrings).

---

## 3. The catalog a run sees

`tools/toolsets.py:build_agent_toolsets` is the whole policy:

```python
prefixed = [TolerantTools(ts).prefixed(name) for name, ts in categories.items()]
stack = (CombinedToolset(prefixed)
         .prepared(_enabled_gate)     # drop what `tools/offered.py:is_offered` withholds
         .prepared(_approval_gate)    # mark what this level asks about, so Pydantic AI defers it
         .prepared(_describe))        # restate in catalog names, offer narration
return [RecoveringToolset(stack, call_timeout_s=...)]   # a raise is a result the model reads
```

Names are `category_tool`. A category a manifest declares dormant (only `plugins`) is withheld until `search_tools` loads it; every other tool, the operator's external tools included, loads from the first request. Plan withholds the tools that change things (`services/tool_policy.py`), so a Plan turn doesn't carry their schemas.

| Category | Tools | Backing |
|---|---|---|
| `shell` | `run_command`, `start_command`, `check_command`, `stop_command`, `request_egress` | the harness `Shell` in the conversation's VM (`services/vm/machines.py`) |
| `files` | `read_file`, `edit_file`, `write_file`, `grep`, `list_files` | the harness `FileSystem` over the home's host folders (`services/home`), wrapped by `tools/files.py` for read-before-edit and stale-write refusal |
| `web` | `search`, `fetch` | `services/search`, SearXNG, web fetch's Chromium in the services VM |
| `browse` | the harness Playwright tools | `services/browser`: the operator's browser, with their sign-ins |
| `tasks`, `plan`, `ask` | `tasks_write`; `plan_enter`, `plan_submit`; `ask_user_question` | the turn's checklist; `~/session/plan.md`; the harness `AskUser` |
| `agents` | `spawn`, `message`, `stop`, `list`, `merge`, `discard` | `services/subagents/`, `tools/delegation.py` (§7) |
| `platform` | `search`, `read` | `services/corpus` over conversations, memory, uploads, indexed folders and reports |
| `project` | `open_worktree`, `commit`, `keep_repository`, `set_hook` | `services/projects`: a worktree, a commit through the backend's git, and the two exits a checkout's git needs (§5) |
| `view` | `view_show` | `services/artifacts` and the conversation's previews |
| `calendar`, `mail`, `routines` | `calendar_agenda`, `calendar_save`, `calendar_delete`; `mail_list`, `mail_read`, `mail_send`, `mail_mark`; `routines_run_now` | the calendar service and the Mail and Routines built-in plugins |
| `settings`, `vault`, `plugins` | `settings_read`, `settings_change`; `vault_get`; `plugins_test`, `plugins_open_window` | settings, the vault, plugin drafts run in a fresh VM ([`45-plugins.md`](./45-plugins.md)) |
| chassis | `run_code`, `load_capability` | programmatic tool calls in Monty; the harness `Skills` over `~/skills` and the project's skill folders (`agent/skills.py`) |

Tool output past the spill threshold is saved under `~/session/tool-output/` and the model gets a preview and the path (`tools/spill.py`). Results from personal categories (calendar, memory, vault, the corpus, agents, the browser) are never written there, since the folder is plaintext: they stay in the context under their own caps, and an external tool's result is cut.

---

## 4. The agent's computer

**The machine.** Each conversation gets its own smolvm machine (`ConversationMachines`), booted from the guest image on its first command and reaped when idle or when `sandbox_max_sessions` is reached; a reap leaves the mounted folders untouched. Commands run as `agent`, which has the host owner's uid and gid so the mounted folders are its own, and no root. `sudo apt-install <name>` (`vm/apt-install`, package names only) is the one command sudo runs. The platform's own root steps run with an environment that names no folder the agent can write, and the agent's environment is set only after root is dropped (`services/vm/guest.py`), so a program or Python package it leaves in its session folder never runs as root. The image carries uv, Python 3.12 to 3.14, bun and Node. uv keeps a project's environment in `.venv-vm`, since it would replace a `.venv` built for the operator's machine; the image's Pythons sit outside the session folder, so conversations sharing a checkout share a working `.venv-vm`. Any other Python is downloaded into one conversation's session folder, so the next conversation to open that checkout rebuilds its `.venv-vm`. `node_modules` has no separate copy for the VM, so the agent installs JavaScript packages in a worktree. Package caches live in the session folder, one per conversation. With the VM disabled or its image unbuilt, the shell, browser and search report unavailable; nothing falls back to the host. There is no host shell.

**The home** (`services/home/paths.py`; `~` is `/home/agent`):

| Place | Holds | Agent's access |
|---|---|---|
| `~/session` | this conversation's folder: `plan.md`, attachments, reports, `tool-output/`, sub-agents' folders, `.history/transcript.md` (written by the platform) | writable; `.history` read-only to the file tools and covered in the machine, where it holds only a note to use them |
| `~/sessions` | every other conversation's folder (`s<id>`) with its transcript | read-only to the file tools; not mounted in the machine |
| `~/memory` | the operator's memory as Markdown files, and `MEMORY.md`, the index | writable; read-only in a private chat |
| `~/skills`, `~/agents`, `~/plugins`, `~/routines` | what the operator published, written out from the sealed stores on each change (`services/library.py`) | read-only |
| `~/drafts/{skills,agents,plugins,routines}` | what the agent drafts for the operator to publish | writable |
| `~/projects/<slug>` | each project the operator registered: their own folder, mounted live | writable for the thread's own project |
| `~/worktrees/<name>` | a worktree the agent opened | writable |
| `~/worktrees/<slug>-<handle>` | a sub-agent's worktree, in its parent's home | writable to the parent's file tools; not mounted in the parent's machine, only in the sub-agent's own |

**Added folders** (`services/home/thread_folders.py`). The operator can give a thread any folder of their machine from its composer, before the first message, later, or during a run. It is mounted at `~/projects/<slug>` for that thread and the sub-agents that share its files, writable or read-only as the operator set it, until they remove it. It is stored as a project row marked `one_off`, which no listing, other thread or backup shows; one first added in a private thread has a neutral name, since names aren't sealed. Its size is never checked. `services/projects/folder_policy.py` refuses the system's folders, the home folder itself, its hidden folders but a few (`.dotfiles`, and editors' settings such as `.config/nvim`), and the others holding keys or sign-ins. The routes sit under `/operator`, which no API token reaches, and no tool changes a thread's folders. Read-only holds at every level and never becomes an ask. A running turn sees a change at its next tool call; the machine restarts at its next command. A thread in a worktree has no share left for one.

A mount is the operator's folder itself, never a copy (`staged=False`, pinned by a test), so a file the agent writes is in their editor as it lands, and an edit they make is in the guest's files as it lands. The file tools act on the same host folders without the VM.

**How the folders reach the guest** (`services/vm/mounts.py`). smol passes each virtio-fs share to the guest kernel as one command-line environment variable. The kernel accepts 32 such variables and smol needs most of them for its own, so a machine boots with at most 18 shares offline and 10 with a network; the command line itself is capped at 2048 bytes (both measured on aarch64 with smolmachines 1.36.1). On x86_64 libkrun runs out of interrupt lines first, at 8 shares offline and 7 with a network (measured on 1.45.16), so a worktree thread can't run commands there. The binds therefore share devices: each share is mounted under a root-only `/srv/hm` (not `/run`, whose contents the guest's runtime copies into a 64 MB tmpfs at boot), and a root script at boot bind-mounts every folder to its path. A bind shares a share only when both are read-only or both writable, so the host itself exports every read-only folder read-only. A checkout's `.git` inside a writable checkout is the exception: the writable share above it exports it too, so only a guest without root keeps it read-only. `~/session/.history` needs no share: the script covers it with an empty read-only tmpfs holding a note, which, like a bind, holds against an agent without root. A spec past either cap is refused before a running machine is ended. A worktree thread needs 10 shares, whatever number of sub-agents it has; a thread in a project needs 6 (5 when the agent made its repository), and each further project it may write needs 2.

Guest inotify sees host edits only partly (virtio-fs reports them as creates and deletes when the guest revalidates, and not always), so a watcher in the guest that polls is the reliable one.

**Who wrote a file.** Every conversation machine runs `vm/write_watch.py` as root from boot to delete. It uses fanotify on each share's whole filesystem, which in the guest reports a content write (a cut by path included) only when a guest process makes it, through any mount namespace, plus inotify for renames (paired moves, which only a guest rename produces). Its reports feed one host-side log, `services/vm/guest_writes.py`, numbered across every agent and kept by host path and by inode, which guest and host share, so a write through a hard link names the file. An agent's tool that writes from the host (the file tools) marks the folders that agent can write in the same log for as long as it runs, so every thread reading those folders sees it.

A reader takes the log's number before it reads the files and settles the log (a barrier through the watch of each running machine that mounts them) after. The window between an earlier read's first number and a later read's second decides:
- a file edited in place with a report in the window was changed by an agent's process, and one without a report, outside any host call on its folder, by the operator;
- a change during another agent's host call on its folder is unknown;
- a name that now points at another file, or at none, is unknown while a machine mounting it ran, because a link, a symlink, a new folder or a delete is reported from neither side. An editor's atomic save on the host is unknown too while the machine runs;
- a window the watch can't vouch for (not yet ready, lost track, a failed barrier, processes that wouldn't stop, a machine that outlived its delete, or older than the log keeps) is unknown.

Three readers ask it:
- standing instruction files (`tools/standing_files.py`), where unknown counts as an agent's, and every version an agent left there stays data whenever the file holds it again, after a put-back too;
- the files-changed notice (`services/home/reads.py`), which names who changed each file;
- a command's diff (`tools/shell.py`), which leaves out the operator's edits.

Before a machine is deleted, every process of the agent's is killed until none is left, and a last barrier is taken, so nothing it ran writes unreported. Its window closes only once the delete is confirmed.

**The Private area** has its own encrypted volume under the vault's `private` subkey (`services/private_container.py`). It holds private threads' session folders, is mounted only while the area is open, and only a private thread's machine mounts it; closing the area, locking the vault or stopping releases those machines first. While it is closed no turn starts on a private thread by itself: reports, messages and notices wait in its inbox and go out when the area opens. A turn already running is not stopped.

**File operations the backend makes in VM-writable folders follow no link.** Every read, write, listing, stat, removal and move there goes through `services/home/within.py`, which opens each folder from the one before with `O_NOFOLLOW` and refuses anything but a regular file at the leaf. A link the agent plants, or swaps in between two calls, can't point a host-side operation at the operator's files, and a FIFO can't hang one. Project slash-commands, project skills and the files carried into a worktree child are read and written the same way.

**Previews are walled off.** A dev server's page is served under a CSP sandbox with `connect-src`, `form-action` and `frame-src` limited to its own origin, and no popups (`routes/previews.py`). The app's own CSP limits `frame-src` to the frontend and API origins and `blob:`, so a framed preview or plugin window can't navigate itself to another site. An HTML view is framed from a blob, which would run under the app's policy, so each one is sealed with its own meta CSP that allows its scripts and styles and no requests, forms or frames (`frontend/src/lib/api/sealHtml.ts`). An image in the agent's answer loads only when the operator clicks it, since its address is the model's to write (`frontend/src/ui/components/remoteImages.ts`).

---

## 5. Reversibility

**Checkpoints** (`services/home/checkpoints.py`). Each project, and the operator's memory and drafts, has a bare git store under the encrypted volume, outside every mount, run with no system or global config and hooks, fsmonitor, pager and signing pinned off. A turn's first write takes a `before` snapshot; each run in the turn moves its `after`. "Put back this turn" (`POST /conversations/{id}/turns/put-back`) restores each path the turn changed, and reports, rather than overwrites, one changed since. A private chat's snapshots go to stores on the Private area's volume, and refuse to run while it is closed. Forgetting a conversation prunes the objects only it reached, and a session folder's store goes once the folder does (deleted, or filed into the Private area).

An added folder has no checkpoints and no command diffs: it can be any size, and the operator is told to keep a copy. Edits by the file tools are still recorded and can be put back one by one, and the put-back dialog names the added folders it doesn't cover.

**Every change shows the same way.** A VM command's effect on the writable folders is diffed against the checkpoint store before and after it (`services/home/command_changes.py`) and shown on its card as a patch, like a file tool's edit. A background command is diffed at each check.

**Edits respect the operator's.** The file tools refuse an edit to a file the agent hasn't read, or that changed since it read it (`services/home/reads.py:FileReads`). A file it read that someone else changed reaches it as a notice with the diff before its next request. A shell command can still overwrite; it shows and can be put back.

**Git.** A checkout's `objects/`, `refs/`, `logs/`, `index` and `HEAD` follow the mount; `config`, `hooks/` and `info/` are bound read-only, and without root that holds. `project_commit` commits through the backend's git with the same pins. A `.git` the agent creates, nested or at a project root, and a worktree's `config.worktree`, are moved to `volume/quarantine`, never deleted (`services/home/git_watch.py`); keeping one is the exit `project_keep_repository`, and enabling a hook is the exit `project_set_hook`. An added folder may hold repositories of the operator's: those there when the machine boots are locked read-only inside it, which takes no share, and are known by inode, so one stays theirs when the agent moves its folder. One that appears later is theirs too when the write log says no machine wrote anything in it that git runs or obeys, and is then locked the same way; one that can't be told is moved out. The file tools, which write from the host, refuse a path inside any bare repository, and one that would complete a new one. What the watch had not reached is moved out once the machine is deleted, and before the next one boots. The quarantine move follows no link. The platform's own git never trusts the tree: `services/projects/repo.py` passes `--git-dir`/`--work-tree`, pins signing, external diff and textconv off, and refuses to run on a root whose `.git` isn't the one recorded when the watch started (`services/projects/own_git.py`), which covers the moment before the quarantine lands. The mount table reads a root's `.git` only when it is the recorded one. The records are kept on the encrypted volume, so a `.git` planted by a machine that outlived a backend crash isn't taken as the baseline after the restart.

---

## 6. What asks

### 6.1 Reach

Every tool has one reach (`services/exits.py`; a feature declares its own on its manifest, and `tests/test_exits.py` pins the table against the live catalog):

- **read** observes and returns.
- **inside** changes what the agent's computer holds: files, a command, the plan, a draft, a spawned agent.
- **exit** acts outside it: `browse_click`, `browse_type_text`, `browse_press_key`, `browse_select_option`, `browse_execute_js`, `browse_handle_next_dialog`, `calendar_save`, `calendar_delete`, `mail_mark`, `routines_run_now`, `settings_change`, `vault_get`, `plugins_test`, `shell_request_egress`, `project_keep_repository`, `project_set_hook`.

The chassis tools are reads: `run_code`'s nested calls keep their own reach, and `load_capability` only adds a published skill's instructions. An unknown name is an exit. An `external_` tool (the operator's MCP servers) asks unless the operator put it on the trust list (`services/external_tools.py`).

A tool can also stop itself from inside the call (`ApprovalRequired`) for a reason only its arguments show:

- `mail_send` asks before it sends; with `draft` it saves a draft and doesn't ask.
- `web_fetch` and `browse_navigate` open freely a URL an operator message, a search result or a page the agent read showed, and a bare origin of a seen or allowlisted host (`services/webfetch/provenance.py`). Anything else is an address the model composed, the shape exfiltration takes, so it asks; the yes covers its host for the conversation. Output the model shapes (shell, files, `browse_execute_js`) never counts as a source.
- A once-only call carries `ONCE_KEY` and asks at every level; no grant answers it.

`mail_send` and `vault_get` ask every time: "always allow" is not offered for them, a routine can't pre-authorize them, and a routine that sends mail stops for the operator on each fire. A file-lease yes (a write outside the thread's project, or to memory or drafts from a private chat) answers that call only. URL provenance counts only real sources: the operator's typed message (not wake turns or the platform's own text), search results and page reads, never the model's own arguments echoed back.

### 6.2 Levels

`services/permissions/levels.py`, ruled on by `decide.py`:

- **Plan** reads. Tools that change something are withheld; the turn ends in `plan_submit`, which only the operator answers and which raises the level.
- **Auto** (the default) runs reads and everything inside, and asks before an exit. A standing grant for the conversation answers a repeat (`services/approval_grants.py`).
- **Full** asks before nothing. It removes the asking, not the VM: commands still run in it, held to its mounts and allowlist.

The task list, plan tools and in-tree coordination are offered at every level. A spawned agent runs at the stricter of its spawner's level and its own.

### 6.3 Egress

The machine's allowlist (`egress_allowed_domains`, package registries and source hosts by default, plus what the operator granted the conversation) is enforced by smol. Every admitted connection is handed to the host's gate (`services/vm/egress/gate.py`), which:

- refuses an address that isn't public, and any port but 80 and 443 below Full; a NAT64 address is judged by the IPv4 inside it;
- terminates TLS with an in-memory CA the machine trusts (`ca.py`), and requires the SNI name and each request's `Host` to be on the allowlist;
- judges each request by its head, then streams the body (`relay.py`). A read (GET, HEAD, OPTIONS with no body, npm's audit) passes. A `git-upload-pack` POST is read in full first (up to 8 MiB, gzip undone) and passes only if every line is fetch negotiation, with capabilities only as git's own words on the first want line; what passes upstream is the body that was judged. Anything else is an upload (`classify.py`): it is stopped with a 403 that says why, and the agent asks with `shell_request_egress(uploads=true)`, unless the thread is at Full. Lowering a thread from Full takes free uploads away from its machine and its running children at once.

A grant changes the running machine's allowlist live (`smol-vmm machine update --reset-allow-list`), so a dev server survives it.

### 6.4 Parking

A call the level asks about is deferred by Pydantic AI before it runs. `agent/gating.py:settle_deferred` rules on each one (level, once-only, grants); what is left goes to `agent/parking.py:park_for_input`, which stores the message history and the requests on the run and emits `approval.required` with the reason (`auto_reason`). The operator's decision resumes the turn through `DeferredToolResults`. The parked state is serialized history, so it survives disconnects and restarts.

---

## 7. Delegation

`agents_spawn` starts an agent on a self-contained task and returns at once; its report arrives as a wake, so a parent never blocks on its child. The roster in its description is built per run from built-ins, the project's agent files (`.claude/agents/`, `.agents/`) and the published agents. A spawned agent works in its parent's files by default; `worktree=true` gives it its own branch, which the parent merges with `agents_merge` or drops with `agents_discard`. Its model is, first match wins: the agent's pin, the model the spawner chose from the operator's choosable list, the `subagent` role, the spawner's own (`services/subagents/models.py`).

A filed `subagent_report` ends the agent's turn: no model request follows it (`agent/turn.py`). Where a request still runs with a report already filed (a verifier re-attempt), it is offered the same tools, so its prefix and capability catalog don't change, and every call in it fails (`agent/code_mode.py`). A stopped agent reaches its parent as a stop, saying who or what stopped it, whether it filed a report first (`harness/manifests/_report_text.py`), and where a worktree agent's work was left (`harness/manifests/_worktree_parking.py`). Every report ends by naming the parent's agents still working, and `agents_list` marks a queued, running or blocked agent as one whose report will arrive, so there is nothing to poll.

A delegation call names the agent it reached: `services/subagents/links.py` reads the handle off the call's own result, and `tool.completed` and a reloaded tool call carry it as `agent`. The model sees nothing extra, and transcripts written before the field existed have it too. `GET /conversations/{id}/subagents` says whom a blocked agent waits on (`waiting_on`: the operator's approval, the operator's answer, or its parent) and names the thread's newest run, which is how an open chat finds a turn a report woke. `GET /conversations/{id}/agent/changes` reads a worktree agent's diff, uncommitted work included, without touching its index.

The operator can message a sub-agent from its own view. The agent keeps its model, level and tools, and its parent is told nothing of the exchange, only what the agent then reports.

A turn that changes nothing the parent was told ends without a report:

- The operator talking to the agent in its own thread. If the agent files a report there, the parent gets it. If its task was still open and it files none, a `report-due` notice sets it going again.
- An agent waiting on agents it spawned. It stays `running`, their reports wake it, and it can't report `done` while one works. An agent whose current turn owes no report doesn't count as working. If the last one it waits on ends without a report, a `report-due` notice sets it going.
- An agent woken after it had reported by a message its parent did not send. Its report stands. One that a new report replaces is kept, up to five.

An agent whose work ended with the process is reported at the next start as stopped by a restart, and `agents_message` continues it. If it had already filed, that report is handed over instead. One with a message waiting in its inbox goes on with that, and one that was only reading a note goes back to the status it had. One blocked on a question or parked on an approval waits as before.

A stopped agent takes no turn until the operator writes to it. Stopping one that waits on its own agents, which has no run to cancel, parks its worktree at once: `agents_stop` returns where the work is, and the panel stops an agent by its thread (`POST /conversations/{id}/agent/stop`).

A background command announces its end the same way (`services/vm/command_watch.py`): a notice with the exit code, which a running turn takes at its next request and an idle operator thread, or an agent waiting on its own, is woken by. An agent whose work is over is not. Only the thread that started a command cancels its notice by reading the end. A pending command keeps its machine from idling out for up to two hours, though not from eviction when room is needed. If the machine or the app ends within that time, the thread is told that too.

---

## 8. Files for what is kept

Memory, skills, agents, plugins and routines are files the agent reads where it works. The sealed stores stay the record and the trust boundary:

- **Memory** is `~/memory/<name>.md` with `description` and `pinned` frontmatter, and `MEMORY.md` as the index. The `memories` table is a sealed index synced from the files, for hybrid recall and the Memory screen. The index (capped) and pinned memories ride every turn's instructions. A built-in weekly routine, "Tidy memory", consolidates the folder (`plugins/routines/services/builtin.py`).
- **Skills, agents, plugins and routines** are drafted in `~/drafts/<kind>/` and published by the operator from their screen, which writes the sealed store; `~/<kind>` is rewritten from the store on each change. A routine draft that keeps a published routine's `id` rewrites it. Publish opens a review of the draft, risky fields first (pre-authorized tools, hosts and secrets, plugin tools that run unasked, the routine it replaces), and sends back a digest of the bytes shown; the backend reads the draft once and refuses with 409 if it changed since (`services/draft_review.py`).

---

## 9. Accepted risks

- **Files the operator's tools execute are ordinary edits.** An `.envrc`, a `Makefile` or a package script the agent changes runs when the operator next uses that tool. These show as diffs and can be put back; they are not blocked.
- **An added folder can be too large to watch.** Past the host's or the guest's limit on watched folders, a repository made there is moved out only when the machine ends, and one the operator makes meanwhile goes with it. The folders are watched apart from the projects, which keep their own watch.
- **Changes in an added folder can't be undone.** A command that deletes or overwrites a file there is final unless the operator kept a copy, which the composer asks for.
- **A crash forgets whose repositories are whose.** One the agent made in an added folder in the instant before the backend crashed is taken for the operator's at the next boot. The inodes aren't stored, since a device number that changed over a reboot would have the operator's own repositories moved out.
- **What the agent reads goes to its model.** With a hosted endpoint, that includes the files of an added folder.
- **Search queries leave.** `web_search` sends its query to third-party engines through SearXNG.
- **Shell writes can overwrite the operator's edits.** The file tools refuse a stale edit, but a command doesn't know what the operator has open. Its change shows on its card and can be put back.
- **Reads are not exits.** A GET to an allowlisted host can carry data in its URL. The allowlist bounds where; the egress gate stops bodies, not query strings. Likewise the object ids in a git fetch's `want` lines are not checked against the remote.
- **The browser is signed in.** `browse_navigate` to a link the agent saw is a GET in the operator's browser, and `browse_scroll`/`browse_hover` hand coordinates to the page's scripts.
- **A worktree shares the operator's refs.** A worktree thread can move or delete local branches through the writable `refs/`; put-back restores files, not refs.
- **Project skills load from the project.** An agent-written `.claude/skills/*` in a writable project loads as a project skill in later turns.
- **A preview in its own tab is outside the app's CSP.** Opened as a top-level page, it can navigate itself away.
- **WebRTC is not fully closed.** Previews and HTML views carry `webrtc 'block'`, which only some browsers enforce; elsewhere a page's script can still reach a STUN/TURN host.- **`host_open` checks, then opens.** The operator's launcher reopens the path after the no-link check, so a link swapped in at that instant can redirect which file opens (never what is written).
- **Pending private forgets live in memory.** Forgetting a private conversation while the area is closed prunes its store at the next open; a restart in between leaves those objects until the next forget.
- **API tokens with a library scope can publish.** A token scoped to `/skills`, `/agents`, `/plugins` or `/tasks` can review and publish a draft, as it could before reviews existed.
- **Project folders are checked against the data folder when added.** One registered before that check is not re-checked.

→ related: [`45-plugins.md`](./45-plugins.md).
