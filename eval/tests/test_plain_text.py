"""The text shown to people loses Markdown marks, never a character of the rule itself (src/lib/plain-text.ts, needs Node)."""
import json
import subprocess
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[2] / "src/lib/plain-text.ts"


def shown(texts: list[str]) -> list[str]:
    code = f"import({json.dumps(MODULE.as_uri())}).then((m) => console.log(JSON.stringify({json.dumps(texts)}.map(m.readableChunk))))"
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True, timeout=30).stdout)


class PlainText(unittest.TestCase):
    def test_marks_go(self):
        self.assertEqual(shown(["**Frist:** `24 h` *sofort*", "INTERN > **Kurz** > - Tablet weg? > - Keine Apps",
                                "Vorab Tabelle [§2 Umfang]: System: Mail | RPO: 24 h"]),
                         ["Frist: 24 h sofort", "INTERN Kurz\n• Tablet weg?\n• Keine Apps", "Vorab\n\nSystem: Mail\nRPO: 24 h"])

    def test_the_rule_stays(self):
        for text in ("CVSS > 9.0 und RPO <= 4 h", "Dateien *.exe und *.bat sperren", "Menü Hardware > USB-Stick", "3 * 4 * 5", "logs/**/alt/**", "Cron: 0 3 * * *"):
            self.assertEqual(shown([text]), [text])


if __name__ == "__main__":
    unittest.main()
