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
scripts/legacy_user_units.sh
eval/evals/arize-phoenix/VERDICT.json
eval/evals/foremerge/VERDICT.json
eval/evals/foremerge/results.json
scripts/stale_launchers.sh
tests/test_install_units.py
tests/test_stale_launchers.py
tests/test_restore_operator_launcher.py
tests/test_lane_graph_legacy_attrs.py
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
- .github/scripts/restore-operator-launcher.py: the guard looks for the old names in fetched launcher bytes and refuses them. The fetch path is scripts/dolios at 4cdb82420647adde825ce66fa499435fbd41aa11.
- eval/evals/arize-phoenix/VERDICT.json: the loop's card-only verdict (landed on main 39508fba/b3782446, 2026-12-07) quotes the project name recorded at receipt main_sha cecd2e51, before the rename. It is evidence; rewriting it would falsify the record.
- eval/evals/foremerge/VERDICT.json and results.json: generated eval records (catalog loop, landed on main 37460c76/83e9b4b6, 2026-12-08) that quote historical path strings pfylib/ and scripts/pfy_build_cloud.py from before the rename. They are evidence; rewriting them would falsify the record.
- scripts/legacy_user_units.sh: names the old user units, including pfy-*.service and pfy-*.timer, so install and the catalog tick can see them.
- scripts/stale_launchers.sh: names the old launchers pfy, deanery, and mentat so install can warn. It does not delete them.
- tests/test_install_units.py: the stub enables pfy-phoenix.timer so the refuse and disable paths are real.
- tests/test_stale_launchers.py: the temp prefix contains the three old launcher names.
- tests/test_restore_operator_launcher.py: the dirty payload contains an old launcher name so the refuse path is real.
- tests/test_lane_graph_legacy_attrs.py: fixture spans use the old span attribute prefix.
- Each listed SKILL.md under skills-external: the port note names the previous repo. The whole skill tree is pinned by tree_sha256 in bootstrap/grok-cli/skills-external/PINS.json. Changing the note would break the pin. No upstream tool in this repo is named Mentat.

