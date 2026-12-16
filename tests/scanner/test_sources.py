import zipfile
from pathlib import Path

import pytest

from apimon.scanner.models import ScanError
from apimon.scanner.pipeline import scan_repository
from apimon.scanner.sources import SourceLimits, acquire_source, iter_source_files


def test_local_scan_merges_spec_and_code_and_raises_confidence(tmp_path: Path):
    (tmp_path / "openapi.yaml").write_text(
        'openapi: 3.0.0\ninfo: {title: Shop, version: "1"}\npaths:\n  /users:\n    get:\n      summary: List users\n      responses: {"200": {description: ok}}\n',
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text('{"dependencies": {"express": "^4.0.0"}}', encoding="utf-8")
    (tmp_path / "app.js").write_text("const app = require('express')();\napp.get('/users', handler);\n", encoding="utf-8")
    result = scan_repository(str(tmp_path))
    matches = [e for e in result.endpoints if (e.method, e.path) == ("GET", "/users")]
    assert len(matches) == 1
    assert matches[0].confidence == "high"
    assert matches[0].source_file == "app.js"
    assert matches[0].source_origin == "spec+code"


def test_zip_source_blocks_path_traversal(tmp_path: Path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../../outside.txt", "bad")
    with pytest.raises(ScanError):
        with acquire_source(str(archive)):
            pass
    assert not (tmp_path.parent / "outside.txt").exists()


def test_zip_source_extracts_and_scans(tmp_path: Path):
    archive = tmp_path / "repo.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("openapi.yaml", 'openapi: 3.0.0\ninfo: {title: Z, version: "1"}\npaths:\n  /z:\n    get:\n      responses: {"200": {description: ok}}\n')
    result = scan_repository(str(archive))
    assert ("GET", "/z") in {(e.method, e.path) for e in result.endpoints}


def test_ignored_dirs_binary_and_size_limits(tmp_path: Path):
    (tmp_path / "keep.py").write_text("print('ok')", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "huge.js").write_text("x" * 5000, encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("secret", encoding="utf-8")
    (tmp_path / "binary.bin").write_bytes(b"\x00\x01\x02")
    (tmp_path / "big.txt").write_text("x" * 5000, encoding="utf-8")
    limits = SourceLimits(max_file_bytes=1000, max_files=50)
    files = list(iter_source_files(tmp_path, limits))
    names = {f.rel_path for f in files if hasattr(f, "rel_path")}
    assert "node_modules/huge.js" not in names
    assert ".git/config" not in names
    assert "big.txt" not in names


def test_rejects_non_github_remote_urls():
    with pytest.raises(ScanError):
        with acquire_source("https://evil.example.com/acme/repo.git"):
            pass


def test_empty_source_fails_cleanly(tmp_path: Path):
    with pytest.raises(ScanError):
        scan_repository(str(tmp_path / "does-not-exist"))


def test_total_size_limit_blocks_scan(tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("y = 2\n", encoding="utf-8")
    limits = SourceLimits(max_total_bytes=5)
    with pytest.raises(ScanError):
        list(iter_source_files(tmp_path, limits))
