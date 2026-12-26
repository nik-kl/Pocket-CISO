"""docs/KOMPONENTEN.md must match the installed packages, and every start of Next.js must have its telemetry switched off."""
import json
import sys
import unittest

import helpers  # noqa: F401  (sys.path, test env)
import eval as ev

sys.path.insert(0, str(ev.ROOT / "scripts"))
import components  # noqa: E402


class Components(unittest.TestCase):
    def test_list_is_current_and_complete(self):
        text = components.render()
        self.assertEqual(text, components.OUT.read_text(encoding="utf-8"), "run: engine/.venv/bin/python scripts/components.py")
        self.assertNotIn("| ? |", text)  # a package without a licence needs a look

    def test_next_telemetry_is_off(self):
        for name, command in json.loads((ev.ROOT / "package.json").read_text(encoding="utf-8"))["scripts"].items():
            if "next " in command:
                self.assertTrue(command.startswith("NEXT_TELEMETRY_DISABLED=1 "), name)
        self.assertIn("\nNEXT_TELEMETRY_DISABLED=1", (ev.ROOT / "scripts" / "serve.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
