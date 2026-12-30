"""Pinning the git settings a repository must not be allowed to choose for us.

A repository's own `.git/config` is content, not configuration: in a worktree it is the
main checkout's file, and the agent, a build script or a guest with root can rewrite it.
Some keys name a program git executes during an ordinary read (`core.fsmonitor` on
`git status`, a pager for anything that prints).

Settings passed as `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_n` / `GIT_CONFIG_VALUE_n` apply
after every config file, so they win. They are pinned here rather than in a `git -c`
prefix because every command in this application's shells is git's caller (`make`, a test
suite, a build script), not only the ones that say `git`.

Two keys qualify, being both read-to-execution and having a value that means "do not":

- ``core.fsmonitor=false`` — no hook program on a status/diff of a working tree;
- ``core.pager=cat`` — a pager is a program too, and it would block on a pipe besides.

`diff.external`, a diff driver's `textconv` and a filter's `clean`/`smudge` also run
programs, but no value switches them off: git reads them as command lines, so an empty
value is a program named "" and pinning ``diff.external=`` makes every `git diff` fail
(git 2.50). The driver names come from the repository's `.gitattributes`, and blanking the
attributes (``GIT_ATTR_SOURCE`` at the empty tree) would also disable git-lfs and
end-of-line normalisation. The backend's own git (`services/projects/repo.py`) passes
`--no-ext-diff --no-textconv` to every diff and runs inside the git fence
(:mod:`services.sandbox.gitfence`), so a filter or merge driver it runs reaches only the
repository it acts on.
"""

from __future__ import annotations

from collections.abc import Mapping

#: Who the platform's commits, and the agent's in the VM, are authored as.
COMMIT_NAME = "Hephaestus"
COMMIT_EMAIL = "hephaestus@localhost"

_PINS: tuple[tuple[str, str], ...] = (
    ("core.fsmonitor", "false"),
    ("core.pager", "cat"),
)


#: Prefix for every `git` this backend runs on the host, a layer under the git fence: no
#: repository-named hook directory, fsmonitor, pager or signing program may run as part of
#: it. Passed as `-c` arguments, which beat the repository's own config. An automatic `gc`
#: must not prune worktrees either: the fence hides the other ones, so they look deleted.
GIT_ARG_PINS: tuple[str, ...] = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.pager=cat",
    "-c",
    "commit.gpgSign=false",
    "-c",
    "tag.gpgSign=false",
    "-c",
    "gc.worktreePruneExpire=never",
)


#: What the backend's host git inherits from the backend's environment; everything else
#: (secrets such as the unlock passphrase, `GIT_*` redirections) stays behind.
_INHERITED = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "TZ", "XDG_CONFIG_HOME")


def host_git_env(base: Mapping[str, str]) -> dict[str, str]:
    """The environment of a host git call, built from scratch: a few keys of ``base``,
    its locale, and the config pins."""
    kept = {k: v for k, v in base.items() if k in _INHERITED or k.startswith("LC_")}
    return git_config_pins(kept)


def git_config_pins(base: Mapping[str, str]) -> dict[str, str]:
    """``base`` plus the git config pins, continuing whatever count it already carries.

    An existing ``GIT_CONFIG_COUNT`` is continued so the operator's own pairs survive; an
    unreadable one is treated as none, since git would reject the existing pairs anyway.
    """
    env = dict(base)
    try:
        start = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        start = 0
    if start < 0:
        start = 0
    for offset, (key, value) in enumerate(_PINS):
        index = start + offset
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    env["GIT_CONFIG_COUNT"] = str(start + len(_PINS))
    return env
