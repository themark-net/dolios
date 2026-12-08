"""Older spans used the pre-rebrand attribute prefix. The graph still shows them.

How this fails: a span that only has deanery.lane_id, deanery.route, and
deanery.iteration is dropped or grouped under the span name. Recovery: prefer
dolios.* and fall back to the old prefix. When both are set, dolios.* wins.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.lane_graph import build_graph, detail  # noqa: E402

TRACE = "01d0a11e01d0a11e01d0a11e01d0a11e"


def _span(span_id: str, name: str, attrs: dict, parent: str | None = None) -> dict:
    return {
        "name": name,
        "context": {"trace_id": TRACE, "span_id": span_id},
        "parent_id": parent,
        "span_kind": "CHAIN",
        "start_time": "2026-12-07T12:00:00Z",
        "end_time": "2026-12-07T12:00:01Z",
        "status_code": "OK",
        "attributes": attrs,
    }


class LegacySpanAttrTests(unittest.TestCase):
    def test_old_prefix_lane_route_and_iteration_still_show(self) -> None:
        spans = [
            _span(
                "root",
                "work",
                {
                    "deanery.lane_id": "old-lane",
                    "deanery.route": "cloud",
                    "deanery.iteration": 4,
                    "deanery.task_class": "eval",
                    "deanery.parent_lane": "catalog-loop",
                },
            ),
            _span(
                "file",
                "file_op",
                {
                    "deanery.lane_id": "old-lane",
                    "deanery.file.path": "docs/OLD.md",
                    "deanery.file.op": "read",
                },
                parent="root",
            ),
            _span(
                "why",
                "reasoning",
                {
                    "deanery.lane_id": "old-lane",
                    "deanery.reasoning.summary": "kept the old span",
                },
                parent="root",
            ),
            _span(
                "tool",
                "mcp-call",
                {
                    "deanery.lane_id": "old-lane",
                    "deanery.mcp": True,
                    "deanery.mcp.server": "codebase-memory",
                    "deanery.mcp.tool": "search",
                },
                parent="root",
            ),
        ]
        graph = build_graph(spans)
        node = next(item for item in graph["nodes"] if item["lane_id"] == "old-lane")
        self.assertEqual(node["route"], "cloud")
        self.assertEqual(node["iteration"], 4)
        self.assertIn("eval", node["summary"]["task"])
        outline = detail(TRACE, "old-lane", spans=spans)
        self.assertTrue(outline["ok"])
        self.assertEqual(outline["tabs"]["file_ops"], [{"path": "docs/OLD.md", "op": "read"}])
        self.assertEqual(outline["tabs"]["reasoning"][0]["summary"], "kept the old span")
        self.assertEqual(outline["tabs"]["mcp_calls"][0]["server"], "codebase-memory")
        self.assertEqual(outline["tabs"]["mcp_calls"][0]["tool"], "search")

    def test_dolios_prefix_wins_when_both_are_present(self) -> None:
        spans = [
            _span(
                "root",
                "work",
                {
                    "dolios.lane_id": "new-lane",
                    "deanery.lane_id": "old-lane",
                    "dolios.route": "local",
                    "deanery.route": "cloud",
                    "dolios.iteration": 2,
                    "deanery.iteration": 9,
                },
            )
        ]
        graph = build_graph(spans)
        lanes = [node["lane_id"] for node in graph["nodes"]]
        self.assertIn("new-lane", lanes)
        self.assertNotIn("old-lane", lanes)
        node = next(item for item in graph["nodes"] if item["lane_id"] == "new-lane")
        self.assertEqual(node["route"], "local")
        self.assertEqual(node["iteration"], 2)
