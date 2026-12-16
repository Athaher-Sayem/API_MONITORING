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
