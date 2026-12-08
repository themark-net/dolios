"""dolioslib -- toolset x harness handoff + hedge (ADR-0017).

Named ``dolioslib`` because the repo root already has an executable file ``dolios``;
``./dolios`` stays the user-facing name and ``scripts/dolios`` dispatches the
``toolset`` / ``hedge`` verbs to :mod:`dolioslib.cli`.

Modules:
  registry  -- load data/harnesses.json + data/toolsets.json; validate shape
  stage_registry -- one data/stages/<slug>.json per tool; load_stages() is the old document
  toolsets  -- matrix() / plan() / apply(); planners wrap scripts/dolios_*_NNN.py via _legacy (T-0121)
  hedge     -- deterministic local-first lane policy + ledger
  loop_paint -- Loop UI fragment: modules + local/cloud hedge (not a harness picker)
  attach    -- one harness-parameterised Attach (data/harnesses.json[].attach); the
               scripts/dolios_attach_usable_*.py files are thin shims over it (T-0121)
  cli       -- argparse front end used by ``./dolios toolset``, ``./dolios hedge``, and ``./dolios lanes``
  lane_spend -- ``./dolios lanes spend``: local session USD and weekly-cap projection
  model_choice -- per-task local/cloud resolve + cost-gated compare
  lane_graph -- local Phoenix lane graph for the operator Runs view (docs/design/LANE-GRAPH-IA.md)
  bot_interface -- ``./dolios bot`` one-shot. Default opencode. DOLIOS_BOT_INTERFACE=hermes opts in.
  setup     -- phase-1 setup / doctor / uninstall (adapters + ledger)
  adapters  -- harness path resolution (no launch)
  _legacy   -- path-import bridge to scripts/dolios_*_NNN.py (see its docstring for who still uses it)

Stdlib only. Python >= 3.12.
"""
from __future__ import annotations

__all__ = ["registry", "toolsets", "hedge", "attach", "loop_paint", "cli", "setup", "adapters"]

def __getattr__(name: str):
    # Keep import light: catalog-loop fixtures copy __init__.py without
    # version.py, and `from dolioslib.model_choice import ...` must still work.
    if name == "__version__":
        from .version import product_version

        return product_version()
    raise AttributeError("module %r has no attribute %r" % (__name__, name))
