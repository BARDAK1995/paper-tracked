"""Every grader of the eval cases can pass under the rules of `claude plugin eval`."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CASES = sorted((REPO / "evals").glob("*/case.yaml"))


def graders(case: Path) -> list[dict]:
    """The graders of a case file, each as its top-level fields. The case files write one field per line."""
    items, inside = [], False
    for line in case.read_text(encoding="utf-8").splitlines():
        if not line.startswith(" "):
            inside = line.rstrip() == "graders:"
            continue
        first = re.match(r"  - (\w+):\s*(.*)$", line)
        field = re.match(r"    (\w+):\s*(.*)$", line)
        if inside and first:
            items.append({first[1]: first[2]})
        elif inside and field and items:
            items[-1][field[1]] = field[2]
    return items


class ToolUsed(unittest.TestCase):
    def test_the_cases_are_read(self):
        self.assertEqual([c.parent.name for c in CASES], ["finalize", "finalize-all", "round", "round-questions", "setup"])
        for case in CASES:
            self.assertTrue(all("name" in g and "type" in g for g in graders(case)), case)

    def test_every_count_range_can_hold(self):
        # A tool_used grader passes when the number of matching calls lies between min, default 1, and max, default
        # unlimited (code.claude.com/docs/en/plugin-evals). A tool that must never be called needs min 0 and max 0.
        checked = 0
        for case in CASES:
            for grader in graders(case):
                if grader["type"] != "tool_used":
                    continue
                checked += 1
                low, high = int(grader.get("min", 1)), grader.get("max")
                with self.subTest(case=case.parent.name, grader=grader["name"]):
                    self.assertTrue(high is None or low <= int(high), f"min {low} is above max {high}")
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
