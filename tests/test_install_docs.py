"""Names that are not ours in public registries must never appear as install commands."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = ("apimon", "docs", "examples", "frontend/src", "sdks", ".github")
SUFFIXES = {".md", ".py", ".ts", ".tsx", ".yml", ".php"}
# The brief is a historical document and warns about its own install command.
SKIP = {"node_modules", "web", "dist", "vendor", "product-brief.md"}
FOREIGN_INSTALL = re.compile(
    r"pip install (--upgrade )?[\"']?apimon(-sdk)?\b|npm (install|i) @apimon/|twine upload.* dist/\*$"
)


def test_no_install_command_uses_a_registry_name_we_do_not_own():
    # "apimon" on PyPI is a different project.
    files = [path for folder in FOLDERS for path in (ROOT / folder).rglob("*") if path.suffix in SUFFIXES]
    files = [path for path in files if not SKIP & set(path.relative_to(ROOT).parts)]
    assert len(files) > 100
    found = [
        f"{path.relative_to(ROOT)}: {line.strip()[:100]}"
        for path in files
        for line in path.read_text(encoding="utf-8").splitlines()
        if FOREIGN_INSTALL.search(line)
    ]
    assert found == []
