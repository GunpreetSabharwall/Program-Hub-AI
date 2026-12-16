#!/usr/bin/env python3
"""PM Narrative Autopilot (Epic 1).

Fills the "PM narrative" placeholder in the newest week of program/PROGRAM-CHANGELOG.md.

Code computes the facts (what shipped, blockers opened and resolved, open risks) from
the changelog skeleton and the source repos. Claude only turns those facts into a few
sentences. A draft that mentions a number not found in the facts is rejected.

When the draft cannot be produced (no API key, API error, refusal, rejected draft), the
placeholder is replaced by a short note asking the PM to write the narrative, so the
workflow still opens a pull request the PM can edit.

    python agent/narrative_agent.py                  # fill the newest week, write the file
    python agent/narrative_agent.py --dry-run        # print the result, change nothing
    python agent/narrative_agent.py --no-ai          # skip Claude (fallback note)
    python agent/narrative_agent.py --offline        # skip GitHub; use the changelog only

This script never commits or pushes; the workflow does that.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Template

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "program" / "PROGRAM-CHANGELOG.md"
PROMPT = ROOT / "agent" / "prompts" / "narrative.txt"

MODEL = os.environ.get("NARRATIVE_MODEL", "claude-sonnet-5-5")
PLACEHOLDER = "<!-- PM: add narrative for this week here -->"
EMPTY_NOTE = "*No narrative added yet.*"
DRAFT_MARKER = "<!-- PM narrative drafted by Program Hub Agent"

WEEK_HEADING = re.compile(r"^## Week of (\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)
NUMBER = re.compile(r"\d+(?:\.\d+)?")


# --------------------------------------------------------------------------- facts


@dataclass
class InitiativeFacts:
    slug: str
    name: str
    source_repo: str
    shipped: list = field(default_factory=list)  # titles closed this week
    shipped_count: int = 0
    open_blockers: list = field(default_factory=list)
    new_blockers: list = field(default_factory=list)
    resolved_blockers: list = field(default_factory=list)
    open_dependencies: int | None = None  # None when GitHub was not read
    data_note: str = ""

    @property
    def open_risks(self) -> int | None:
        if self.open_dependencies is None:
            return None
        return len(self.open_blockers) + self.open_dependencies


def load_configs(root: Path = ROOT) -> list:
    configs = []
    for path in sorted((root / "initiatives").glob("*/config.yml")):
        cfg = yaml.safe_load(path.read_text()) or {}
        if cfg.get("status", "active") != "active":
            continue
        configs.append(cfg)
    return configs


def enabled_configs(configs: list) -> list:
    """Initiatives that opted in with `narrative_enabled: true`."""
    return [c for c in configs if c.get("narrative_enabled") is True]


def split_weeks(text: str) -> list:
    """[(week, start, end)] for each "## Week of" section, newest (first) first."""
    heads = list(WEEK_HEADING.finditer(text))
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        out.append((m.group(1), m.start(), end))
    return out


def table_rows(section: str, heading: str) -> list:
    """Rows of the markdown table under `### heading` as lists of cells."""
    m = re.search(rf"^### {re.escape(heading)}\s*$(.*?)(?=^### |^---\s*$|\Z)", section, re.MULTILINE | re.DOTALL)
    if not m:
        return []
    rows = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip("|"))]
        rows.append(cells)
    return rows[1:] if rows else []  # drop the header row


def by_initiative(rows: list) -> dict:
    out: dict = {}
    for cells in rows:
        if len(cells) >= 2:
            out.setdefault(cells[0], []).append(cells[1])
    return out


def facts_from_changelog(configs: list, newest: str, previous: str | None) -> list:
    shipped = by_initiative(table_rows(newest, "Shipped"))
    blockers_now = by_initiative(table_rows(newest, "Open Blockers"))
    blockers_before = by_initiative(table_rows(previous, "Open Blockers")) if previous else {}
    facts = []
    for cfg in configs:
        name = cfg["name"]
        now = blockers_now.get(name, [])
        before = blockers_before.get(name, [])
        facts.append(InitiativeFacts(
            slug=cfg["slug"],
            name=name,
            source_repo=cfg.get("source_repo", ""),
            shipped=shipped.get(name, []),
            shipped_count=len(shipped.get(name, [])),
            open_blockers=now,
            new_blockers=[t for t in now if t not in before] if previous else [],
            resolved_blockers=[t for t in before if t not in now],
        ))
    return facts


def github_get(url: str, token: str | None, params: dict) -> list:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"token {token}"
    items, page = [], 1
    while True:
        resp = requests.get(url, headers=headers, params={**params, "per_page": 100, "page": page}, timeout=30)
        resp.raise_for_status()
        batch = resp.json()
        items.extend(batch)
        if len(batch) < 100 or page >= 10:
            return items
        page += 1


def enrich_from_github(facts: list, configs: list, token: str | None, now: datetime | None = None) -> None:
    """Exact closed-issue count for the last 7 days and open dependency count, per initiative.

    The changelog skeleton lists at most 10 shipped items per initiative, so the count
    comes from the issues list, over the same 7-day window the skeleton uses. A repo
    that cannot be read keeps the changelog figures.
    """
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=7)
    by_slug = {c["slug"]: c for c in configs}
    for f in facts:
        cfg = by_slug[f.slug]
        repo = f.source_repo
        if not repo:
            f.data_note = "no source repo configured"
            continue
        base = f"https://api.github.com/repos/{repo}/issues"
        try:
            closed = github_get(base, token, {"state": "closed", "since": since.isoformat()})
            closed = [
                i for i in closed
                if "pull_request" not in i
                and i.get("state_reason") in (None, "completed")
                and i.get("closed_at")
                and datetime.fromisoformat(i["closed_at"].replace("Z", "+00:00")) >= since
            ]
            dep_label = (cfg.get("labels") or {}).get("dependency", "dependency")
            deps = github_get(base, token, {"state": "open", "labels": dep_label})
        except requests.RequestException as exc:
            f.data_note = f"GitHub not readable ({exc.__class__.__name__}); changelog figures only"
            continue
        f.shipped_count = max(f.shipped_count, len(closed))
        f.open_dependencies = len([i for i in deps if "pull_request" not in i])


def facts_text(facts: list) -> str:
    """The facts block given to the model, and the reference for the number check."""
    lines = []
    total_shipped = sum(f.shipped_count for f in facts)
    total_blockers = sum(len(f.open_blockers) for f in facts)
    lines.append(f"Program: {len(facts)} initiatives; {total_shipped} issues closed this week; "
                 f"{total_blockers} open blockers.")
    for f in facts:
        lines.append("")
        lines.append(f"Initiative {f.name} (slug {f.slug}):")
        lines.append(f"- Issues closed this week: {f.shipped_count}")
        for t in f.shipped:
            lines.append(f"  - shipped: {t}")
        lines.append(f"- Open blockers: {len(f.open_blockers)}")
        for t in f.open_blockers:
            lines.append(f"  - blocked: {t}")
        lines.append(f"- New blockers since last week: {len(f.new_blockers)}")
        for t in f.new_blockers:
            lines.append(f"  - new blocker: {t}")
        lines.append(f"- Blockers resolved since last week: {len(f.resolved_blockers)}")
        for t in f.resolved_blockers:
            lines.append(f"  - resolved: {t}")
        if f.open_risks is not None:
            lines.append(f"- Open risks (blockers plus dependencies): {f.open_risks}")
        if f.data_note:
            lines.append(f"- Data note: {f.data_note}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- drafting


SCHEMA = {
    "type": "object",
    "properties": {
        "program_summary": {"type": "string"},
        "initiatives": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"slug": {"type": "string"}, "narrative": {"type": "string"}},
                "required": ["slug", "narrative"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["program_summary", "initiatives"],
    "additionalProperties": False,
}


class DraftRejected(Exception):
    pass


def build_prompt(week: str, facts: list, template_path: Path = PROMPT) -> str:
    template = Template(template_path.read_text())
    return template.safe_substitute(
        week=week,
        facts=facts_text(facts),
        initiative_list=", ".join(f"{f.name} (slug {f.slug})" for f in facts),
    )


def call_claude(prompt: str, client=None) -> dict:
    """One structured-output request. Raises on API errors and refusals."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": SCHEMA},
        },
        messages=[{"role": "user", "content": prompt}],
    )
    if response.stop_reason == "refusal":
        raise DraftRejected("the model declined the request")
    if response.stop_reason == "max_tokens":
        raise DraftRejected("the draft was cut off")
    text = next((b.text for b in response.content if b.type == "text"), "")
    return json.loads(text)


def check_draft(draft: dict, facts: list, reference: str) -> dict:
    """Keep only known slugs, require every initiative, and reject invented numbers."""
    wanted = {f.slug for f in facts}
    narratives = {}
    for entry in draft.get("initiatives", []):
        slug, text = entry.get("slug"), (entry.get("narrative") or "").strip()
        if slug in wanted and text:
            narratives[slug] = text
    missing = wanted - narratives.keys()
    if missing:
        raise DraftRejected(f"no narrative for {', '.join(sorted(missing))}")
    summary = (draft.get("program_summary") or "").strip()
    if not summary:
        raise DraftRejected("no program summary")
    allowed = set(NUMBER.findall(reference))
    for text in [summary, *narratives.values()]:
        invented = [n for n in NUMBER.findall(text) if n not in allowed]
        if invented:
            raise DraftRejected(f"the draft mentions numbers not in the facts: {', '.join(invented)}")
    return {"program_summary": summary, "initiatives": narratives}


# --------------------------------------------------------------------------- writing


def render_narrative(checked: dict, facts: list) -> str:
    lines = [
        f"{DRAFT_MARKER} ({MODEL}, prompt agent/prompts/narrative.txt). "
        "Edit it in the pull request if needed, then comment /approve. -->",
        f"**Program:** {checked['program_summary']}",
        "",
    ]
    for f in facts:
        lines.append(f"- **{f.name}:** {checked['initiatives'][f.slug]}")
    return "\n".join(lines)


def render_fallback(reason: str) -> str:
    return (
        f"{PLACEHOLDER}\n"
        f"*The narrative draft is not available this week ({reason}). "
        "Edit this file in the pull request to add it, then comment /approve.*"
    )


def fill_section(text: str, start: int, end: int, block: str) -> str:
    section = text[start:end]
    pattern = re.compile(re.escape(PLACEHOLDER) + r"\n(?:\*[^\n]*\*)?")
    if not pattern.search(section):
        raise ValueError("no narrative placeholder in the newest week")
    section = pattern.sub(lambda _: block, section, count=1)
    return text[:start] + section + text[end:]


def pr_body(week: str, status: str, reason: str, facts: list) -> str:
    lines = [f"## PM narrative for the week of {week}", ""]
    if status == "drafted":
        lines += [
            f"Program Hub Agent drafted the narrative with `{MODEL}` from the facts below.",
            "Every number in it was checked against these facts.",
        ]
    else:
        lines += [f"The agent could not draft the narrative ({reason}). Please write it in this PR."]
    lines += [
        "",
        "**To publish:** edit the text in this PR if you want, then comment `/approve` "
        "(repo owners, members and collaborators only). Close the PR to discard it.",
        "",
        "### Facts given to the agent",
        "",
        "| Initiative | Closed this week | Open blockers | New | Resolved | Open risks |",
        "|---|---|---|---|---|---|",
    ]
    for f in facts:
        risks = "n/a" if f.open_risks is None else str(f.open_risks)
        lines.append(f"| {f.name} | {f.shipped_count} | {len(f.open_blockers)} | "
                     f"{len(f.new_blockers)} | {len(f.resolved_blockers)} | {risks} |")
    notes = [f"- {f.name}: {f.data_note}" for f in facts if f.data_note]
    if notes:
        lines += ["", "Data notes:", *notes]
    return "\n".join(lines) + "\n"


def set_output(**values) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as fh:
            for k, v in values.items():
                fh.write(f"{k}={v}\n")


# --------------------------------------------------------------------------- main


def run(args, client=None) -> str:
    """Returns the status: drafted, fallback or nothing."""
    changelog = Path(args.changelog)
    if not changelog.exists():
        print(f"{changelog} does not exist; nothing to do.")
        return "nothing"
    text = changelog.read_text()
    weeks = split_weeks(text)
    if not weeks:
        print("The changelog has no weekly section; nothing to do.")
        return "nothing"
    week, start, end = weeks[0]
    newest = text[start:end]
    previous = text[weeks[1][1]:weeks[1][2]] if len(weeks) > 1 else None
    set_output(week=week)

    if PLACEHOLDER not in newest:
        print(f"Week of {week} already has a narrative; nothing to do.")
        return "nothing"

    configs = enabled_configs(load_configs(Path(args.root)))
    if not configs:
        print("No initiative has narrative_enabled: true; nothing to do.")
        return "nothing"

    facts = facts_from_changelog(configs, newest, previous)
    if not args.offline:
        token = os.environ.get("OCTO_PAT") or os.environ.get("GITHUB_TOKEN")
        enrich_from_github(facts, configs, token)
    reference = facts_text(facts)

    status, reason = "fallback", ""
    if args.no_ai:
        reason = "AI drafting turned off"
    elif not (os.environ.get("ANTHROPIC_API_KEY") or client):
        reason = "ANTHROPIC_API_KEY is not set"
    else:
        try:
            draft = call_claude(build_prompt(week, facts), client)
            checked = check_draft(draft, facts, reference + f" {week}")
            block, status = render_narrative(checked, facts), "drafted"
        except DraftRejected as exc:
            reason = str(exc)
        except Exception as exc:  # API, network or JSON errors: degrade, never fail the run
            reason = f"API call failed: {exc.__class__.__name__}"
    if status == "fallback":
        print(f"Narrative not drafted: {reason}", file=sys.stderr)
        block = render_fallback(reason)

    updated = fill_section(text, start, end, block)
    body = pr_body(week, status, reason, facts)
    if args.dry_run:
        _, new_start, new_end = split_weeks(updated)[0]
        print(updated[new_start:new_end])
        print("\n--- PR body ---\n" + body)
    else:
        changelog.write_text(updated)
        print(f"Wrote {changelog} ({status}).")
    if args.pr_body:
        Path(args.pr_body).write_text(body)
    set_output(status=status)
    return status


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Draft the weekly PM narrative in PROGRAM-CHANGELOG.md.")
    p.add_argument("--dry-run", action="store_true", help="Print the result; change no file.")
    p.add_argument("--no-ai", action="store_true", help="Do not call Claude; write the fallback note.")
    p.add_argument("--offline", action="store_true", help="Do not read GitHub; use the changelog only.")
    p.add_argument("--pr-body", help="Write the pull request description to this file.")
    p.add_argument("--changelog", default=str(CHANGELOG), help=argparse.SUPPRESS)
    p.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    status = run(args)
    print(f"status={status}")


if __name__ == "__main__":
    main()
