# Decision Log — Example Initiative

Architectural decisions affecting this initiative. Each entry corresponds to an issue or PR labeled `adr-required`.

| ADR | Title | Date | Status | Link |
|-----|-------|------|--------|------|
| ADR-001 | Adopt YAML config as single source of truth | 2026-06-18 | Accepted | — |
| ADR-002 | Enable PM Narrative Autopilot through initiative configuration | 2026-12-16 | Proposed | [PR #1](https://github.com/GunpreetSabharwall/Program-Hub-AI/pull/1) |
| ADR-003 | Use Security Automation as the pilot source | 2026-12-22 | Accepted | [PR #1](https://github.com/GunpreetSabharwall/Program-Hub-AI/pull/1) |
| ADR-004 | Allow report workflows to publish generated files | 2026-12-22 | Accepted | [PR #1](https://github.com/GunpreetSabharwall/Program-Hub-AI/pull/1) |

---

## ADR-001: Adopt YAML config as single source of truth

**Date:** 2026-06-18
**Status:** Accepted
**Deciders:** @example-owner

### Context

The initiative needs a canonical place to store metadata (owner, source repo, sprint dates, pod labels) that both humans and automation can read without ambiguity.

### Decision

Store all initiative metadata in `initiatives/<slug>/config.yml`. All scripts and workflows read this file. No metadata lives in workflow files or script constants.

### Consequences

- Adding a new initiative requires only a new config file and a run of `onboard-initiative.py`.
- Changing sprint dates, pod structure, or label names is a single-file YAML edit.
- Workflow matrices must be updated by `onboard-initiative.py` when a new initiative is added.

---

## ADR-002: Enable PM Narrative Autopilot through initiative configuration

**Date:** 2026-12-16  
**Status:** Proposed  
**Deciders:** Pending approval  
**Reference:** [Epic 1 — PR #1](https://github.com/GunpreetSabharwall/Program-Hub-AI/pull/1)

### Context

Weekly program reporting requires PMs to translate delivery evidence into a stakeholder narrative. Epic 1 introduces automated drafting while preserving human accountability and the integrity of calculated delivery metrics.

### Decision

Enable PM Narrative Autopilot through an explicit initiative-level configuration flag.

```yaml
narrative_enabled: true
```

The implementation follows these principles.

- **Code computes, models narrate.** Delivery metrics remain the responsibility of deterministic code.
- **Explicit opt-in.** Only enabled initiatives participate in narrative generation.
- **Human approval.** Generated narratives are submitted through pull requests for review and approval.
- **Graceful degradation.** If model generation fails, the PM can complete the narrative manually.
- **Workflow dependency.** Automatic drafting follows successful completion of the Program Changelog workflow.

### Consequences

- Initiative owners can enable or disable narrative generation through configuration.
- Existing initiatives remain unaffected unless explicitly enabled.
- Narrative changes retain a reviewable GitHub audit trail.
- Automated drafting depends on successful upstream workflows and valid source repository configuration.
- Manual reporting remains available when AI generation is unavailable.

---

## ADR-003: Use Security Automation as the pilot source

**Date:** 2026-12-22  
**Status:** Accepted

### Context

GitHub returned HTTP 422 when five scheduled workflows queried the placeholder repository. The Friday changelog failed, so GitHub skipped the narrative draft.

### Decision

Use the public `GunpreetSabharwall/initiative-security-automation` repository for the pilot. Map AppSec and CloudSec to `pod-appsec` and `pod-cloudsec`, respectively. Keep weekly sync and narrative drafting enabled.

### Consequences

- Retain `example-initiative` temporarily so the existing workflow matrices and report paths continue to resolve.
- Migrate the directory and matrix entries together before adding Security Automation under its permanent slug to avoid duplicate reporting.
- Verify the five workflows separately. Passing PR checks alone does not establish that scheduled reporting works.

---

## ADR-004: Allow report workflows to publish generated files

**Date:** 2026-12-22  
**Status:** Accepted

### Context

All five reporting jobs generated files for Security Automation, but GitHub rejected their pushes with HTTP 403 because the workflow token had read-only access to repository contents.

### Decision

Grant `contents: write` to Initiative Sync, Standup Update, Risk Aggregator, Program Dashboard and Program Changelog. Keep repository defaults and narrative approval permissions unchanged.

### Consequences

Each of these workflows can push commits to the checked-out branch, subject to branch rules. The permission covers repository contents beyond the generated files. Review changes to the scripts and dependencies these workflows run.
