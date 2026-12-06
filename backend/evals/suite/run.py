"""Run the scenarios against the dev instance and write one transcript per model.

    uv run python -m evals.suite.run [--tier smoke|core|full] [--models M ...]
        [--only ID ...] [--area AREA ...] [--label NAME] [--samples N] [--profile NAME]
        [--provider anthropic] [--tpm N] [--local ENDPOINT/MODEL] [--hosted ENDPOINT/MODEL]
        [--subagent-model ENDPOINT/MODEL] [--choosable ENDPOINT/MODEL[=NOTE] ...]
        [--arms base|VARIANT ...]

The dev instance must be up (``dev_instance.py up --detach --with-vm``). ``--tier`` takes
every scenario up to that tier: ``smoke`` runs free on the dev stub, ``core`` (the default)
needs a model and the VM, ``full`` adds the live web, the browser and model routing.
Without ``--models`` the run is one pass, ``A``, on the current ``main`` binding; with
them, each model gets a pass with ``main`` and ``utility`` bound to it. ``--provider``
adds a temporary hosted endpoint, keyed from the environment or ``evals/.env``.
``--profile`` puts a made-up operator's workspace around the run (``profiles/``).

``--local`` and ``--hosted`` name the two models the routing scenarios route between;
``--hosted`` defaults to the model under test. On the dev stub, a second stub endpoint,
``stub-local``, is added for the run and ``--local`` defaults to it. ``--subagent-model``
binds the ``subagent`` role and ``--choosable`` sets the choosable list for every
scenario that doesn't set its own; everything is restored at the end. Any of these may
name the ``--provider`` endpoint, ``"eval anthropic/<model>"``, so a hosted-only run can
route between two of its models.

A run refuses to start while the instance holds a ``~/memory/MEMORY.md`` an earlier run
left; each sample puts the memory folder back as it found it, and its threads are deleted
once it is scored.

On the stub only the scenarios that carry ``stub`` replies run. Output lands in
``evals/suite/runs/<label>/<letter>/``: ``run.json``, ``transcript.md``, ``cost.md`` and
``context/``, with ``key.json`` in the group. Grade with ``.claude/workflows/eval-grade.js``,
which ends by filing the issues and writing each run's ``scorecard.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import shlex
import string
import sys
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx2
from pydantic import ValidationError

from devkit.instance import resolve
from devkit.prompts import render as render_prompt
from evals.drive.client import DevClient
from evals.drive.cost import COST_FILE, render_cost
from evals.drive.instance import (
    HOSTED,
    Binding,
    Endpoint,
    NoMainBinding,
    Session,
    prompt_fingerprint,
    read,
    session,
    temporary_name,
    warm,
)
from evals.drive.keys import ENV_FILE, provider_key
from evals.drive.timeline import redact_home

from .document import render
from .evidence import ProxiedRequest
from .profile import Applied, available, load_profile
from .profile import apply as apply_profile
from .profile import remove as remove_profile
from .record import BARE, CONTEXT_DIR, RUN_FILE, TRANSCRIPT_FILE, Routing, Run
from .routing import RefError, Router, deferred, split_ref
from .sample import Context, Driver, listed_threads, score_and_clear
from .selection import available as unavailable
from .selection import manifest, select, skip_reason
from .setup import stray_index
from .spec import (
    HOSTED_TOKEN,
    KEY_FILE,
    LOCAL_TOKEN,
    RUNS_DIR,
    TIERS,
    Choice,
    Requirement,
    Scenario,
    Tier,
    load_scenarios,
)
from .variants import BASE, VARIANTS_DIR, ArmKey, Variant, load_variant, write_arm

#: The stub endpoint a stub run adds so routing scenarios have a second model to pick.
STUB_LOCAL = "stub-local"
_LABEL = "eval"
_DEFAULT_TPM = 1_600_000


class _Args(argparse.Namespace):
    tier: Tier = "core"
    models: list[str] | None = None
    only: list[str] | None = None
    area: list[str] | None = None
    label: str | None = None
    samples: int = 1
    profile: str | None = None
    provider: str | None = None
    tpm: int | None = None
    local: str | None = None
    hosted: str | None = None
    subagent_model: str = ""
    choosable: list[str] | None = None
    arms: list[str] | None = None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="evals.suite.run")
    add = parser.add_argument
    _ = add("--tier", choices=TIERS, default="core", help="every scenario up to this tier")
    _ = add("--models", nargs="+", help="model ids on the main endpoint, one pass each")
    _ = add("--only", nargs="*", help="scenario ids to run, whatever their tier")
    _ = add("--area", nargs="*", help="scenario areas to run")
    _ = add("--label", help="name of the run group")
    _ = add("--samples", type=int, default=1)
    _ = add("--profile", help=f"workspace profile to run in: {', '.join(available())}")
    _ = add(
        "--provider", choices=sorted(HOSTED), help=f"a temporary endpoint keyed from {ENV_FILE}"
    )
    _ = add("--tpm", type=int, help="prompt tokens per minute to stay under")
    _ = add("--local", help="the routing scenarios' local model, ENDPOINT/MODEL")
    _ = add("--hosted", help="the routing scenarios' hosted model (default: the model under test)")
    _ = add("--subagent-model", default="", help="bind the subagent role, ENDPOINT/MODEL")
    _ = add("--choosable", nargs="*", help="the choosable list, ENDPOINT/MODEL[=NOTE] each")
    _ = add(
        "--arms",
        nargs="+",
        help=f"trial arms: `{BASE}` or a name in evals/suite/variants/, one pass each",
    )
    return parser


def _arms(names: list[str] | None) -> dict[str, Variant | None] | str:
    """Each arm's variant (``None`` for the base), or why one can't be loaded."""
    names = names or [BASE]
    if len(set(names)) < len(names):
        return f"--arms names an arm twice: {' '.join(names)}"
    arms: dict[str, Variant | None] = {}
    for name in names:
        try:
            arms[name] = None if name == BASE else load_variant(name)
        except FileNotFoundError:
            return f"no variant {name!r} in {VARIANTS_DIR}"
        except KeyError as exc:
            return f"variant {name!r} names {exc}, which the register doesn't hold"
        except (tomllib.TOMLDecodeError, ValidationError) as exc:
            return f"variant {name!r} is malformed: {exc}"
    return arms


def _choices(raw: list[str] | None) -> list[Choice]:
    out: list[Choice] = []
    for item in raw or []:
        ref, _, note = item.partition("=")
        _ = split_ref(ref)
        out.append(Choice(ref=ref, note=note))
    return out


def _save(run: Run, run_dir: Path, scenarios: list[Scenario]) -> None:
    _ = (run_dir / RUN_FILE).write_text(redact_home(run.model_dump_json(indent=2)))
    _ = (run_dir / TRANSCRIPT_FILE).write_text(redact_home(render(run, scenarios)))


async def _stub_local(driver: Driver, main: Endpoint) -> Endpoint:
    """The second stub endpoint, reusing one an interrupted run left behind."""
    for endpoint in await driver.endpoints():
        if endpoint.name == STUB_LOCAL:
            return endpoint
    body = {
        "name": STUB_LOCAL,
        "provider": main.provider,
        "base_url": main.base_url,
        "model": main.model,
        "context_window": 128_000,
    }
    return read(await driver.http.post("/models/endpoints", json=body), Endpoint)


async def _pass(
    driver: Driver,
    run: Run,
    run_dir: Path,
    scenarios: list[Scenario],
    *,
    samples: int,
    live: Session,
    context: Context,
    missing: dict[Requirement, str],
) -> None:
    for scenario in scenarios:
        reason = skip_reason(scenario, missing, stub=live.stub)
        if reason := reason or context.router.resolvable(scenario.routing):
            run.skipped[scenario.id] = reason
            continue
        for number in range(1, samples + 1):
            print(f"  {scenario.id} #{number} …", flush=True)
            if number == 1:
                live.proxy.arm(run_dir / CONTEXT_DIR / f"{scenario.id}.json")
            bucket = f"{scenario.id}#{number}"
            live.attribute(bucket)
            before = await listed_threads(driver.http, scenario)
            record, evidence = await driver.sample(scenario, number, context)
            record.usage = live.take(bucket)
            requests = [
                ProxiedRequest(endpoint=r.endpoint, model=r.model, tools=r.tools, seen=r.seen)
                for r in live.take_requests(bucket)
            ]
            await score_and_clear(driver.http, scenario, record, evidence, requests, before)
            run.samples.append(record)
            _save(run, run_dir, scenarios)
            failed = [c.label for c in record.failed_checks()]
            print(f"    {record.problem or 'ok'}; {len(failed)} checks failed", flush=True)
            if record.cleanup:
                print(f"    cleanup failed: {'; '.join(record.cleanup)}", flush=True)
            for label in failed:
                print(f"      - {label}", flush=True)
    run.peak_tokens_per_minute = live.window.peak
    _save(run, run_dir, scenarios)
    _ = (run_dir / COST_FILE).write_text(render_cost(run))


async def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv, namespace=_Args())
    arms = _arms(args.arms)
    if isinstance(arms, str):
        print(arms)
        return 2
    hosted = HOSTED[args.provider] if args.provider else None
    api_key = provider_key(hosted.key) if hosted else None
    if hosted and not api_key:
        print(f"No {hosted.key}: set it in the environment or in {ENV_FILE}")
        return 2
    try:
        choosable = _choices(args.choosable)
    except RefError as exc:
        print(exc)
        return 2
    try:
        profile = load_profile(args.profile) if args.profile else None
    except ValueError as exc:
        print(exc)
        return 2
    profile_name = profile.name if profile else BARE
    instance = resolve()
    if (index := stray_index(instance.data_dir)) is not None:
        print(
            f"{index} exists: an earlier run left the agent's memory index, and it would "
            + f"reach every sample's prompt. Delete it (rm {shlex.quote(str(index))}) and "
            + "start again."
        )
        return 2
    selected = select(load_scenarios(), tier=args.tier, only=args.only, areas=args.area)
    if isinstance(selected, str):
        print(selected)
        return 2
    label = args.label or f"{datetime.now(UTC):%Y-%m-%d-%H%M}-{args.tier}"
    group_dir = RUNS_DIR / label
    if group_dir.exists():
        print(f"{group_dir} already exists; pick another --label")
        return 2
    prompt = render_prompt("talos")
    fingerprint = prompt_fingerprint(prompt)
    if hosted and not args.models:
        print("--provider needs --models: the temporary endpoint has no model of its own.")
        return 2
    watched = tuple(
        dict.fromkeys(p.text for v in arms.values() if v is not None for p in v.probes())
    )
    models: list[str | None] = list(args.models) if args.models else [None]
    passes = [(model, arm) for model in models for arm in arms]
    if len(passes) > len(string.ascii_uppercase):
        print(f"{len(passes)} model and arm pairs, but only 26 letters to run them under.")
        return 2
    random.shuffle(passes)
    letters = dict(zip(string.ascii_uppercase, passes, strict=False))

    client = DevClient(instance.backend_url)
    driver = Driver(client, instance)
    applied = Applied()
    added: Endpoint | None = None
    router: Router | None = None
    tpm = args.tpm or (_DEFAULT_TPM if hosted else None)
    try:
        original = await driver.bindings()
        main_binding = original.get("main")
        if not hosted and (main_binding is None or not main_binding.endpoint_ids):
            print("The instance has no main binding to run on.")
            return 2
        if main_binding and main_binding.endpoint_ids and not hosted:
            head = await driver.endpoint(main_binding.endpoint_ids[0])
            if urlparse(head.base_url).port == instance.stub_port and not args.local:
                added = await _stub_local(driver, head)
        endpoints = {e.name: e for e in await driver.endpoints()}
        router = Router(driver, endpoints, choosable=choosable, subagent=args.subagent_model)
        referenced = [args.local or "", args.subagent_model, *(c.ref for c in choosable)]
        temporary = temporary_name(hosted, _LABEL) if hosted else None
        also = [added.id] if added else []
        later: list[str] = []
        for ref in filter(None, referenced):
            try:
                if deferred(ref, temporary):
                    later.append(ref)
                else:
                    also.append(router.endpoint_id(ref)[0])
            except RefError as exc:
                print(exc)
                return 2
        await router.save()
        async with session(
            driver,
            hosted=hosted,
            api_key=api_key,
            tokens_per_minute=tpm,
            label=_LABEL,
            also=also,
            restore=("main", "utility", "subagent"),
        ) as live:
            router.endpoints = {e.name: e for e in await driver.endpoints()}
            for ref in later:
                try:
                    _ = router.endpoint_id(ref)
                except RefError as exc:
                    print(exc)
                    return 2
            group_dir.mkdir(parents=True)
            _ = (group_dir / "prompt.md").write_text(f"`{fingerprint}`\n\n{prompt}\n")
            key = {
                letter: ArmKey(model=m, arm=a, probes=tuple(v.probes()) if (v := arms[a]) else ())
                for letter, (m, a) in letters.items()
            }
            body = {letter: entry.model_dump() for letter, entry in key.items()}
            _ = (group_dir / KEY_FILE).write_text(json.dumps(body, indent=2) + "\n")
            live.watch(watched)
            if profile:
                print(f"Applying the {profile.name} profile …", flush=True)
                await apply_profile(driver.http, instance.root, profile, applied)
            missing = await unavailable(driver, stub=live.stub)
            for letter, (model, arm) in letters.items():
                print(f"→ run {letter}", flush=True)
                variant = arms[arm]
                write_arm(instance.prompt_variant_file, variant)
                if model is not None:
                    binding = Binding(endpoint_ids=[live.endpoint.id], model=model)
                    await driver.bind("main", binding)
                    await driver.bind("utility", binding)
                    if not live.stub and not live.temporary:
                        await warm(live.endpoint.base_url, model)
                under_test = model or (main_binding.model if main_binding else None)
                under_test = under_test or live.endpoint.model or ""
                # Empty when unknown, which skips the scenarios that need it.
                local = args.local or (f"{STUB_LOCAL}/{under_test}" if added and under_test else "")
                hosted_ref = args.hosted or (
                    f"{live.endpoint.name}/{under_test}" if under_test else ""
                )
                router.tokens = {LOCAL_TOKEN: local, HOSTED_TOKEN: hosted_ref}
                await router.run_defaults()
                stub_url = f"http://127.0.0.1:{instance.stub_port}" if live.stub else None
                run = Run(
                    group=label,
                    name=letter,
                    started_at=f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
                    # A variant arm ships different text, so it gets a fingerprint of its own.
                    prompt_fingerprint=fingerprint
                    if variant is None
                    else prompt_fingerprint(prompt + json.dumps(variant.rewrites())),
                    stub=live.stub,
                    manifest=manifest(
                        selected,
                        tier=args.tier,
                        samples=args.samples,
                        profile=profile_name,
                    ),
                    provider=live.endpoint.provider,
                    routing=Routing(
                        local=local,
                        hosted=hosted_ref,
                        subagent=args.subagent_model,
                        choosable=[c.ref for c in choosable],
                    ),
                )
                run_dir = group_dir / letter
                run_dir.mkdir()
                await _pass(
                    driver,
                    run,
                    run_dir,
                    selected,
                    samples=args.samples,
                    live=live,
                    context=Context(router, stub_url, dict(router.tokens)),
                    missing=missing,
                )
                print(f"  wrote {run_dir / TRANSCRIPT_FILE}", flush=True)
    except NoMainBinding as exc:
        print(exc)
        return 2
    finally:
        write_arm(instance.prompt_variant_file, None)
        for problem in await remove_profile(driver.http, applied):
            print(f"Could not undo: {problem}")
        for problem in await router.restore() if router else []:
            print(f"Could not restore: {problem}")
        if added is not None:
            try:
                await driver.remove_endpoint(added.id)
            except httpx2.HTTPError as exc:
                print(f"Could not remove {STUB_LOCAL}: {exc}")
        await client.aclose()
    print(f"\nRun group: {group_dir}\nGrade it with .claude/workflows/eval-grade.js.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
