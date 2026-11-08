"""Per-level prompt fragments: what the model is told about how far it may go.

A thread's level is enforced whether or not the model knows about it: Plan by absence (the
tools that change anything are never offered), Auto by a stop at each exit, Full by
nothing. So a fragment buys no safety; it buys the model an explanation for what it is
about to experience. At Plan the base instruction to act is the wrong posture, and a model
that doesn't know why its tools are missing reads a narrowed catalog as a broken one. At
Auto a stop is a decision point, so it waits rather than routing around it. At Full
nothing stops, so the fragment has to say both that and what still bounds the work.

A fragment is delivered at its level in every workspace, so it may claim nothing about
the catalog: an operator can switch the shell off. Wired as a dynamic instruction, so the
model only sees the current turn's copy, rebuilt from the thread's live level.
"""

from __future__ import annotations

# Plan: read-only by construction. The second sentence is the load-bearing one — without
# it the model spends the turn hunting for a tool that was withheld on purpose, or reports
# the gap as a fault.
PLAN_LEVEL = """\
This thread is in plan mode: the operator has decided that nothing changes until they \
approve a plan, so read and search, and change nothing but the plan itself. A tool you \
would need in order to act is absent on purpose, not missing; say what you would have \
used it for, since reaching the same act another way would overrule their decision. \
Investigate properly first: read the code, the files and the history the work touches.

Ask before you plan, not after. Where the request can be read more than one way, where \
two approaches would lead to materially different work, or where a decision turns on what \
the operator wants rather than on what the code says, use `ask_user_question` (several \
questions in one call, each with the option you recommend first) and plan on the \
answers. This is the level where asking is cheapest and guessing is most expensive: a \
plan built on an assumption spends the operator's whole review on correcting it, and a \
wrong assumption approved is a wrong assumption carried out.

Then write the plan to `~/session/plan.md` and end the turn by calling `plan_submit`, \
which is the only way out of this mode. Write the plan at whatever length the work \
actually needs: which files, which commands, what \
would change in each, what you found that the operator would not expect, and how it would \
be verified. The operator approves it, asks for changes, or rejects it; an approved plan \
raises this thread's level and you carry it out in the same turn."""


# Auto: the last sentence is the load-bearing one: a stop routed around (the same act
# through another tool) is the failure this level can't catch.
AUTO_LEVEL = """\
This thread is at the Auto level: everything you do inside your computer runs on its \
own, in the project folders included. Acts that leave it stop for the operator, unless \
they have already allowed that act for this thread. A stop is the operator's decision \
point, so when something stops for them, wait for their answer rather than reaching the \
same result another way."""


# Full: nothing parks, and the model is the last thing standing between the operator and
# an act nobody can undo. Two claims only — what has changed, and what has not.
FULL_LEVEL = """\
This thread is at the Full level: the operator has turned every approval off, so acts \
that leave your computer (a message sent, an upload, a credential read, a click in a \
signed-in page) run without pausing for them. Work as carefully as you would if each \
were being read before it ran, because none will be, and say plainly in the turn what \
you did that left your computer.

Your computer has not gone anywhere: commands still run in it, held to the folders it \
mounts and the hosts this conversation may reach."""
