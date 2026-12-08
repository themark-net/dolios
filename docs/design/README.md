# dolios design index

Harness/model takeover map for operator-facing Design DoDs. Product locks also live in `docs/DESIGN.md` and ADRs under `docs/adr/`.

**Pending queue:** see a private ops note (CEO pause snapshot 2026-09-24).

## Packages

| Package | Files | Status |
|---------|-------|--------|
| Desktop / Gab #228 | `DESKTOP-SPEC.md`, `DESKTOP-SPEC-228.md`, a private ops note | Shipped / reference |
| Jev #230 | a private ops note, `JEV-230-CUA-S1-FORMS-LOCK.md` | Design lock on main |
| Jev org × dolios dogfood | `JEV-DECISION-LAYER-AND-DOLIOS-DOGFOOD.md` | Plan (docs PR #259) |
| Loop #243 | `LOOP-243-*.md` (journey, IA, wireframes, non-goals, DevBot handoff) | **Shipped** via PR #243 @ tip `7ea4c8f` - keep for history + regression |
| Lane graph | `LANE-GRAPH-IA.md` | Runs tab under Loop. Reads local Phoenix. |
| UX school | `UX-SCHOOL.md` | Foundations |

## How to use

1. Read a private ops note for open issues / HOLD PRs.
2. For a slice, open its `*-DEVBOT-HANDOFF.md` first, then journey / IA / wireframes / non-goals.
3. Do not start catalog PRs #70-#75 without founder RELEASE.
