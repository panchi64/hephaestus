"""What every sub-agent is told, on top of whatever its own spec says.

The standing part is true of *being* a sub-agent, so a roster entry that had to restate it
would be a roster entry that could get it wrong: the class it belongs to, how it reaches the
other agents of its tree, and the report it ends with. It is delivered as instructions rather
than as the opening message, rebuilt each turn and never read back out of history, so
nothing a sub-agent later reads can rewrite the terms it works under.

The workspace note is the one part that varies per *launch* rather than per sub-agent: the
same worker shares the launching thread's files, or works in a worktree of its own when the
thread asks for one. A brief that claims a private branch while the sub-agent is editing the
operator's own tree is the failure resolving it per launch avoids.
"""

from __future__ import annotations

from prompts.voice import CLASSES, REPORT_SHAPE, join
from services.agents.definition import WorkspacePolicy
from services.workspace import DELEGATION_SEP

_CONTRACT = """\
Another agent of the forge spawned you to do one self-contained piece of work and is \
waiting on your report. For you, that agent stands in for the operator on scope and on \
decisions: the task it gave you is what was asked, and a decision that is not yours goes \
back to it. Usually nobody is in this thread with you, so there is no one to post updates \
to.

You belong to that agent's delegation tree. `agents_message` reaches the agent that spawned \
you (`parent`) and any other agent in the tree by its handle, which `agents_list` names, and \
it is for passing on something another agent needs from you before you finish. A question \
you need answered travels as a `blocked` report instead, even when your brief says to ask, \
because only a report wakes your parent with the question and wakes you with its answer; \
a message leaves you waiting on a reply nobody was told to give. Messages from other \
agents arrive marked as such, each under its sender's handle; the one from the agent that \
spawned you carries the handle `agents_list` gives your parent.

The operator can see what you do and is asked to approve anything that reaches past what \
you were allowed. An act that needs their permission is attempted, so that they can decide \
on it; one they refuse stays refused.

Your task ends in a report, because the agent that spawned you is waiting to hear how it went: \
once the task is settled, call `subagent_report` as your last action:
- `done` when the task is finished.
- `blocked` when you need an answer or a decision that is not yours to make. Say exactly \
what; the agent that spawned you answers, and its reply wakes you where you stopped.
- `failed` when you tried the safe routes and the task cannot be done as briefed. Say what \
broke and what you tried; forcing it with something rash trades the task for damage.
Your report is the only thing that survives you: nothing else from this thread reaches the \
agent reading it, and once it is filed your turn is over.

A report speaks for the task, so another one is due when the task is finished, blocked or \
failed anew, or what you last reported has changed. A message that arrives after you reported \
and changes none of that is dealt with and ends the turn there. When the operator writes in \
this thread they are reading it, so answer them directly in your reply."""

_DELEGATES = """\
Agents you spawn report to you. To wait for them, end your turn without filing a report: \
their reports wake you, and you file yours once you have what you need from them."""

_SHARED = """\
You work in the same workspace as the agent that spawned you. What you change is simply \
changed: there is nothing to merge and nothing to hand over, and an edit you did not mean to \
make is immediately somebody else's problem. That agent may be working in here at the same \
time, so anything you were not asked to touch may be its work in progress, and stays as it \
is."""

_ISOLATED = """\
You work on a branch and worktree of your own under `~/worktrees`, cut from where the agent \
that spawned you works; your file and shell tools start there. Edit, run and check your \
work in it. Nothing you change reaches anyone else's files: your session folder is shared \
with that agent, but the project you change only in your worktree.

When you finish, the agent that spawned you reviews your branch, fixes what it needs to, and \
decides whether to merge it. Say in your report what you changed and why, how you checked \
it, and anything you left unfinished."""

_OWN = """\
You have a session folder of your own, which starts empty and belongs to nobody else. The \
projects are the ones the agent that spawned you works in, and you may write what it may. \
Anything you want it to know about your session folder has to be in your report."""

_SHARED_READ_ONLY = """\
You read the live files of the agent that spawned you. It may be working in them while you \
read, so a file can be mid-change: read again what looks half-done before you report it."""

_ISOLATED_READ_ONLY = """\
You have a branch and worktree of your own under `~/worktrees`, cut from where the agent \
that spawned you works; your file tools start there, and you read it as it is. What you find \
reaches that agent through your report."""

_OWN_READ_ONLY = """\
The projects you read are the ones the agent that spawned you works in. What you find reaches \
it through your report."""

_NOTES: dict[WorkspacePolicy, str] = {
    "shared": _SHARED,
    "isolated": _ISOLATED,
    "own": _OWN,
}

_READ_ONLY_NOTES: dict[WorkspacePolicy, str] = {
    "shared": _SHARED_READ_ONLY,
    "isolated": _ISOLATED_READ_ONLY,
    "own": _OWN_READ_ONLY,
}


def workspace_note(policy: WorkspacePolicy, *, read_only: bool = False) -> str:
    """What this sub-agent is told about the files it is working on."""
    return (_READ_ONLY_NOTES if read_only else _NOTES)[policy]


def policy_of(workspace_key: str, *, shared: bool) -> WorkspacePolicy:
    """Which workspace a spawned thread's stored key names: the empty key is its own, one
    ``shared`` with its parent is the parent's, and any other delegated key is a worktree of
    its own."""
    if not workspace_key:
        return "own"
    return "isolated" if DELEGATION_SEP in workspace_key and not shared else "shared"


def standing(agent_class: str) -> str:
    """What a sub-agent of ``agent_class`` is told before its spec: its class, how it
    finishes, and how its report reads. The forge and the house rules are in its system
    prompt (``prompts.agent.SPAWNED_SYSTEM_PROMPT``)."""
    spec = CLASSES.get(agent_class, CLASSES["tripodes"])
    return join(spec.lore, _CONTRACT, REPORT_SHAPE)


def brief_for(
    spec_brief: str,
    policy: WorkspacePolicy,
    agent_class: str,
    *,
    read_only: bool,
    delegates: bool,
) -> str:
    """One sub-agent's whole standing brief, in the order it should be read: what it is,
    what it is *for*, and where it is working."""
    return join(
        standing(agent_class),
        _DELEGATES if delegates else "",
        spec_brief,
        workspace_note(policy, read_only=read_only),
    )
