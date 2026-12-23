"""Every section the backend links to has to exist in the settings dialog."""

from __future__ import annotations

import re
from pathlib import Path

from core.settings_sections import SettingsSection

FRONTEND = Path(__file__).parents[2] / "frontend" / "src"


def test_every_section_the_backend_sends_exists_in_the_dialog():
    declared = [
        FRONTEND / "app" / "settings-dialog" / "sections.ts",
        *FRONTEND.glob("plugins/*/plugin.ts"),
    ]
    source = "".join(path.read_text(encoding="utf-8") for path in declared)
    missing = [s.value for s in SettingsSection if not re.search(rf'\bid: "{s.value}"', source)]
    assert missing == []
