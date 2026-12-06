from typer.main import get_command
from typer.testing import CliRunner

from vflow.main import app


runner = CliRunner()


def test_removed_commands_are_absent() -> None:
    command = get_command(app)

    assert not {"prep", "pull", "create-select", "remove-duplicates"} & set(
        command.commands
    )


def test_removed_ingest_flags_are_absent() -> None:
    result = runner.invoke(app, ["ingest", "--help"])

    assert result.exit_code == 0, result.output
    for option in ("--force", "--skip-laptop", "--workspace", "--split-by-gap"):
        assert option not in result.output


def test_removed_backup_deletion_flags_are_absent() -> None:
    backup_help = runner.invoke(app, ["backup", "--help"])
    verify_help = runner.invoke(app, ["verify-backup", "--help"])

    assert backup_help.exit_code == 0, backup_help.output
    assert verify_help.exit_code == 0, verify_help.output
    assert "--delete-source" not in backup_help.output
    assert "--allow-delete" not in verify_help.output


def test_archive_help_names_the_story_options() -> None:
    result = runner.invoke(app, ["archive", "--help"])

    assert result.exit_code == 0, result.output
    for option in ("--story", "--file", "--loose", "--dry-run"):
        assert option in result.output
    for retired in ("--type", "--shoot", "--project"):
        assert retired not in result.output


def test_relink_is_a_command() -> None:
    result = runner.invoke(app, ["relink", "--help"])

    assert result.exit_code == 0, result.output
    for option in ("--map", "--project", "--all-projects", "--dry-run"):
        assert option in result.output


def test_verify_backup_offers_checksums() -> None:
    result = runner.invoke(app, ["verify-backup", "--help"])

    assert "--checksum" in result.output


def test_story_working_copy_options_are_in_help() -> None:
    checkout_help = runner.invoke(app, ["checkout", "--help"])
    cleanup_help = runner.invoke(app, ["cleanup", "--help"])
    archive_help = runner.invoke(app, ["archive", "--help"])

    for result in (checkout_help, cleanup_help, archive_help):
        assert result.exit_code == 0, result.output
    assert "--story" in checkout_help.output
    for option in ("--story", "--list", "--yes", "--confirm"):
        assert option in cleanup_help.output
    assert "--on-change" in archive_help.output
