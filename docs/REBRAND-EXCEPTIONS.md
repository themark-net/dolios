# Rebrand exceptions

These tracked paths may still contain the pre-Dolios spellings. The checker
reads only the machine-readable section. One glob or path per line.

## Machine-readable

CHANGELOG.md
README.md
docs/DECISIONS.md
docs/HANDOFF-dolios-rebrand.md
docs/REBRAND-EXCEPTIONS.md
.github/scripts/restore-operator-launcher.py
bootstrap/grok-cli/skills-external/claude-unified-agents/accessibility-auditor/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/ai-engineer/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/api-designer/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/backend-architect/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/code-reviewer/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/database-specialist/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/devops-engineer/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/e2e-test-specialist/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/error-detective/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/incident-responder/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/monitoring-specialist/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/orchestrator/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/performance-engineer/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/prompt-engineer/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/security-auditor/SKILL.md
bootstrap/grok-cli/skills-external/claude-unified-agents/ux-designer/SKILL.md

## Reasons

- CHANGELOG.md: historical entries keep the names used at the time. The 2026-12-07 entry records the rename.
- README.md: one history line only: Formerly pfy-deanery / pfy-mentat (renamed to Dolios 2026-12-07).
- docs/DECISIONS.md: the 2026-12-07 decision names the old concepts.
- docs/HANDOFF-dolios-rebrand.md: old-to-new table for the operator.
- docs/REBRAND-EXCEPTIONS.md: this file names the old spellings in the reasons.
- .github/scripts/restore-operator-launcher.py: the raw URL keeps scripts/pfy because that is the path at pinned commit 22a2f2448f9565643ac1b62fa5f9c6026547eb1a. Git history is not rewritten.
- Each listed SKILL.md under skills-external: the port note names the previous repo. The whole skill tree is pinned by tree_sha256 in bootstrap/grok-cli/skills-external/PINS.json. Changing the note would break the pin. No upstream tool in this repo is named Mentat.

