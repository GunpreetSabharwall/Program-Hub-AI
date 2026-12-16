# Program Hub Agent

The agent layer adds judgment and language on top of Program Hub's scripts. The rule for
every agent here: **code computes, the model narrates.** Facts and numbers come from
GitHub and Program Hub's own files; Claude only writes about them, and its output is
checked before anything is published. Agents never commit or push; their workflows do.

| Epic | Agent | Workflow | Status |
|------|-------|----------|--------|
| 1 | PM Narrative Autopilot (`narrative_agent.py`) | `narrative-draft.yml`, `narrative-approve.yml` | Live |

## Epic 1 · PM Narrative Autopilot

Every Friday, `program-changelog.yml` adds a new week to `program/PROGRAM-CHANGELOG.md`
with an empty "PM narrative" placeholder. When it finishes, `narrative-draft.yml`:

1. runs `agent/narrative_agent.py`, which
   - reads the new week's skeleton (what shipped, open blockers) and the previous week's,
     to work out blockers that are new and blockers that were resolved;
   - reads each source repo for the exact number of issues closed in the last 7 days and
     the open dependency count (open risks = blockers + dependencies);
   - asks Claude for a 2-3 sentence program summary and 2-3 sentences per initiative,
     using the prompt in `agent/prompts/narrative.txt`;
   - rejects the draft if it skips an initiative or mentions any number that is not in
     the facts;
2. opens a pull request `PM narrative: week of <date>` with the label `pm-narrative`.
   The PR description lists the facts the agent was given, so the PM can check the text.

The PM edits the text in the PR if needed and comments **`/approve`**.
`narrative-approve.yml` then squash-merges the PR. Only repository owners, organization
members and collaborators can approve; other people's comments are ignored.

**If the draft cannot be written** (no API key, API error, refusal, rejected draft), the
PR is still opened, with a note in place of the narrative saying why. The PM writes the
narrative in the PR and approves it the same way. The placeholder marker stays, so running
the workflow again later retries the draft.

### Turning it on for an initiative

Add one line to `initiatives/<slug>/config.yml`:

```yaml
narrative_enabled: true
```

Initiatives without it are left out of the narrative. With none turned on, nothing runs.

### Editing the prompt

Edit `agent/prompts/narrative.txt`; no code change is needed. It uses three placeholders:
`$week`, `$facts` and `$initiative_list`. Other `$` signs and braces are left as they are.

### Set-up

| What | Where | Why |
|------|-------|-----|
| `ANTHROPIC_API_KEY` | Settings → Secrets and variables → Actions | Draft the narrative. Without it, PRs open with the fallback note. |
| `OCTO_PAT` | same | Read source repos; open the PR so CI runs on it. Needs **Contents: read and write** and **Pull requests: read and write** on this repository, plus read access to the source repos. |
| Model | `NARRATIVE_MODEL` environment variable | Default `claude-sonnet-5-5`. |

Server-side refusal fallbacks are on (`fallbacks: "default"`): if the model declines,
the API retries on Anthropic's recommended fallback model in the same call.

### Running it by hand

```bash
pip install -r agent/requirements.txt
python agent/narrative_agent.py --dry-run             # print the result; change nothing
python agent/narrative_agent.py --dry-run --offline   # also skip GitHub
python agent/narrative_agent.py --no-ai               # write the fallback note
```

Or run **Actions → PM Narrative Draft → Run workflow**.

### Tests

```bash
pip install -r agent/requirements.txt pytest
python -m pytest -q tests
```
