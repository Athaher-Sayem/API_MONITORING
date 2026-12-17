from pathlib import Path

from typer.testing import CliRunner

from apimon.cli.main import app

runner = CliRunner()


def test_status_reports_uninitialized_data_dir(tmp_path: Path):
    result = runner.invoke(app, ["status", "--data-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "not initialized" in result.output.lower()


def test_doctor_passes_for_writable_data_dir(tmp_path: Path):
    result = runner.invoke(app, ["doctor", "--data-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "python" in result.output.lower()
    assert "database" in result.output.lower()
    assert "ok" in result.output.lower()


def test_cli_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "start" in result.output
    assert "status" in result.output
    assert "doctor" in result.output
    assert "init" in result.output
    assert "scan" in result.output


def test_start_exports_data_dir_override_for_uvicorn(tmp_path: Path, monkeypatch):
    import uvicorn

    from apimon.core.config import get_settings

    captured: dict = {}

    def fake_run(app_path: str, **kwargs):
        captured["app_path"] = app_path
        captured["settings"] = get_settings()

    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setenv("APIMON_DATA_DIR", str(tmp_path / "base"))
    started_dir = tmp_path / "started"
    try:
        result = runner.invoke(
            app,
            ["start", "--host", "127.0.0.1", "--port", "8899", "--data-dir", str(started_dir), "--no-browser"],
        )
        assert result.exit_code == 0, result.output
        assert captured["app_path"] == "apimon.main:app"
        assert captured["settings"].data_dir.resolve() == started_dir.resolve()
        assert captured["settings"].port == 8899
        assert captured["settings"].base_url == "http://127.0.0.1:8899"
    finally:
        get_settings.cache_clear()


def test_start_preserves_explicit_base_url_override(tmp_path: Path, monkeypatch):
    import uvicorn

    from apimon.core.config import get_settings

    captured: dict = {}

    def fake_run(app_path: str, **kwargs):
        captured["settings"] = get_settings()

    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setenv("APIMON_DATA_DIR", str(tmp_path / "base"))
    monkeypatch.setenv("APIMON_BASE_URL", "https://monitor.example.com")
    try:
        result = runner.invoke(
            app,
            ["start", "--host", "127.0.0.1", "--port", "8898", "--data-dir", str(tmp_path / "explicit"), "--no-browser"],
        )
        assert result.exit_code == 0, result.output
        assert captured["settings"].base_url == "https://monitor.example.com"
        assert captured["settings"].port == 8898
    finally:
        get_settings.cache_clear()


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "scanner"


def test_init_scans_repository_and_scan_rescans(tmp_path: Path):
    data_dir = tmp_path / "apimon-data"
    fixture = str(FIXTURES / "express")
    result = runner.invoke(
        app,
        [
            "init",
            fixture,
            "--data-dir",
            str(data_dir),
            "--name",
            "Orders CLI",
            "--base-url",
            "http://localhost:9000",
            "--non-interactive",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Endpoints discovered: 4" in result.output
    assert "express" in result.output.lower()
    assert "http://localhost:9000" in result.output

    status = runner.invoke(app, ["status", "--data-dir", str(data_dir)])
    assert status.exit_code == 0, status.output
    assert "Projects:   1" in status.output
    assert "Endpoints:  4" in status.output

    rescan = runner.invoke(app, ["scan", "--data-dir", str(data_dir), "--non-interactive"])
    assert rescan.exit_code == 0, rescan.output
    assert "Endpoints discovered: 4" in rescan.output
    assert "Pending changes:     0" in rescan.output


def test_scan_without_project_fails_cleanly(tmp_path: Path):
    result = runner.invoke(app, ["scan", "--data-dir", str(tmp_path), "--non-interactive"])
    assert result.exit_code != 0
    assert "no project" in result.output.lower()
