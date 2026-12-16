import importlib.util
import json
import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from apimon.cli.main import app
from apimon.core.config import clear_settings_cache

runner = CliRunner()
ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "scanner" / "express"

_spec = importlib.util.spec_from_file_location("apimon_license_gen_cli_test", ROOT / "tools" / "license-gen" / "license_gen.py")
license_gen = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(license_gen)


def _init_project(data_dir: Path) -> None:
    result = runner.invoke(
        app,
        ["init", str(FIXTURE), "--data-dir", str(data_dir), "--name", "Orders CLI", "--base-url", "http://localhost:9000", "--non-interactive"],
    )
    assert result.exit_code == 0, result.output


def test_backup_creates_consistent_sqlite_copy(tmp_path: Path):
    data_dir = tmp_path / "data"
    _init_project(data_dir)
    backup_path = tmp_path / "backups" / "orders.db"
    result = runner.invoke(app, ["backup", "--data-dir", str(data_dir), "--output", str(backup_path)])
    assert result.exit_code == 0, result.output
    assert "Backup written to" in result.output
    assert backup_path.exists() and backup_path.stat().st_size > 0
    connection = sqlite3.connect(backup_path)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("select count(*) from endpoints").fetchone()[0] == 4
        assert connection.execute("select count(*) from projects").fetchone()[0] == 1
    finally:
        connection.close()


def test_export_json_and_csv_without_secrets(tmp_path: Path):
    data_dir = tmp_path / "data"
    _init_project(data_dir)
    json_out = tmp_path / "catalog.json"
    result = runner.invoke(app, ["export", "Orders CLI", "--data-dir", str(data_dir), "--format", "json", "--output", str(json_out)])
    assert result.exit_code == 0, result.output
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["project"]["name"] == "Orders CLI"
    assert len(data["endpoints"]) == 4
    assert {item["method"] for item in data["endpoints"]} == {"GET", "POST"}
    assert "webhook" not in json_out.read_text(encoding="utf-8").lower() or "secret" not in json_out.read_text(encoding="utf-8").lower()
    assert "encrypted" not in json_out.read_text(encoding="utf-8").lower()

    csv_out = tmp_path / "catalog.csv"
    csv_result = runner.invoke(app, ["export", "Orders CLI", "--data-dir", str(data_dir), "--format", "csv", "--output", str(csv_out)])
    assert csv_result.exit_code == 0, csv_result.output
    text = csv_out.read_text(encoding="utf-8")
    assert "method,path,name,service" in text
    assert "/api/users" in text and "/health" in text
    assert len(text.strip().splitlines()) == 5


def test_license_install_cli_with_real_public_key(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    private_key, public_key = license_gen.generate_keypair()
    monkeypatch.setenv("APIMON_LICENSE_PUBLIC_KEY", public_key)
    clear_settings_cache()
    try:
        license_key = license_gen.sign_payload(
            license_gen.build_payload(customer_name="CLI Customer", customer_email="ops@example.com", plan="pro"), private_key
        )
        result = runner.invoke(app, ["license", "install", license_key, "--data-dir", str(data_dir)])
        assert result.exit_code == 0, result.output
        assert "Plan:     pro" in result.output
        assert "CLI Customer" in result.output
        assert "projects=5" in result.output

        bad = runner.invoke(app, ["license", "install", "APIMON1.invalid.signature", "--data-dir", str(data_dir)])
        assert bad.exit_code != 0
        assert "not installed" in bad.output.lower()
    finally:
        monkeypatch.delenv("APIMON_LICENSE_PUBLIC_KEY", raising=False)
        clear_settings_cache()
