"""CLI integration tests (no network, no IMAP)."""
import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from synthdata_mail.cli import cli

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def runner():
    return CliRunner()


class TestValidateCommand:
    def test_valid_dataset_exits_0(self, runner):
        result = runner.invoke(cli, ["validate", "--dataset", str(FIXTURES / "valid_dataset.json")])
        assert result.exit_code == 0
        assert "3 contacts" in result.output
        assert "4 emails" in result.output
        assert "2 events" in result.output

    def test_invalid_schema_exits_1(self, runner):
        result = runner.invoke(cli, ["validate", "--dataset", str(FIXTURES / "invalid_dataset_schema.json")])
        assert result.exit_code == 1

    def test_dangling_refs_exits_1(self, runner):
        result = runner.invoke(cli, ["validate", "--dataset", str(FIXTURES / "invalid_dataset_dangling_refs.json")])
        assert result.exit_code == 1
        assert "c-does-not-exist" in result.output or "c-does-not-exist" in (result.output + str(result.exception))

    def test_missing_file_exits_1(self, runner):
        result = runner.invoke(cli, ["validate", "--dataset", "/nonexistent/path.json"])
        assert result.exit_code == 1


class TestGenerateCommand:
    def test_generates_output_files(self, runner, tmp_path):
        result = runner.invoke(
            cli,
            ["generate", "--dataset", str(FIXTURES / "valid_dataset.json"), "--output-dir", str(tmp_path)],
        )
        assert result.exit_code == 0
        assert (tmp_path / "contacts.vcf").exists()
        assert (tmp_path / "contacts.csv").exists()
        assert (tmp_path / "events.ics").exists()

    def test_contacts_vcf_parseable(self, runner, tmp_path):
        runner.invoke(
            cli,
            ["generate", "--dataset", str(FIXTURES / "valid_dataset.json"), "--output-dir", str(tmp_path)],
        )
        import vobject
        content = (tmp_path / "contacts.vcf").read_text()
        cards = list(vobject.readComponents(content))
        assert len(cards) == 3  # valid_dataset has 3 contacts

    def test_events_ics_parseable(self, runner, tmp_path):
        runner.invoke(
            cli,
            ["generate", "--dataset", str(FIXTURES / "valid_dataset.json"), "--output-dir", str(tmp_path)],
        )
        from icalendar import Calendar
        content = (tmp_path / "events.ics").read_bytes()
        cal = Calendar.from_ical(content)
        vevents = [c for c in cal.walk() if c.name == "VEVENT"]
        assert len(vevents) == 2  # valid_dataset has 2 events

    def test_invalid_dataset_exits_1(self, runner, tmp_path):
        result = runner.invoke(
            cli,
            ["generate", "--dataset", str(FIXTURES / "invalid_dataset_schema.json"), "--output-dir", str(tmp_path)],
        )
        assert result.exit_code == 1
        assert not (tmp_path / "contacts.vcf").exists()

    def test_default_output_dir(self, runner, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(
            cli,
            ["generate", "--dataset", str(FIXTURES / "valid_dataset.json")],
        )
        assert result.exit_code == 0
        assert (tmp_path / "output" / "contacts.vcf").exists()

    def test_idempotent(self, runner, tmp_path):
        args = ["generate", "--dataset", str(FIXTURES / "valid_dataset.json"), "--output-dir", str(tmp_path)]
        runner.invoke(cli, args)
        size1 = (tmp_path / "contacts.vcf").stat().st_size
        runner.invoke(cli, args)
        size2 = (tmp_path / "contacts.vcf").stat().st_size
        assert size1 == size2


class TestHistoryCommand:
    def test_empty_history(self, runner, tmp_path, monkeypatch):
        import synthdata_mail.history as hist_module
        monkeypatch.setattr(hist_module, "HISTORY_FILE", tmp_path / "history.jsonl")
        result = runner.invoke(cli, ["history"])
        assert result.exit_code == 0
        assert "No history" in result.output

    def test_shows_logged_run(self, runner, tmp_path, monkeypatch):
        import synthdata_mail.history as hist_module
        history_path = tmp_path / "history.jsonl"
        monkeypatch.setattr(hist_module, "HISTORY_FILE", history_path)
        hist_module.log_run(
            mailbox="demo@example.com",
            server_host="mail.example.com",
            action="seed",
            batch_id="batch-abc",
            counts={"attempted": 50, "succeeded": 50, "failed": 0},
            status="success",
        )
        result = runner.invoke(cli, ["history"])
        assert result.exit_code == 0
        assert "batch-abc" in result.output
        assert "seed" in result.output

    def test_filter_by_mailbox(self, runner, tmp_path, monkeypatch):
        import synthdata_mail.history as hist_module
        history_path = tmp_path / "history.jsonl"
        monkeypatch.setattr(hist_module, "HISTORY_FILE", history_path)
        hist_module.log_run(
            mailbox="alice@example.com",
            server_host="mail.example.com",
            action="seed",
            batch_id="batch-a",
            status="success",
        )
        hist_module.log_run(
            mailbox="bob@example.com",
            server_host="mail.example.com",
            action="seed",
            batch_id="batch-b",
            status="success",
        )
        result = runner.invoke(cli, ["history", "--mailbox", "alice@example.com"])
        assert "batch-a" in result.output
        assert "batch-b" not in result.output


class TestResetCommandValidation:
    def test_requires_batch_id_or_wipe_all(self, runner):
        result = runner.invoke(cli, ["reset", "--server", "mail.example.com", "--username", "test@example.com"])
        assert result.exit_code == 1

    def test_batch_id_and_wipe_all_mutually_exclusive(self, runner):
        result = runner.invoke(
            cli,
            ["reset", "--server", "mail.example.com", "--username", "test@example.com",
             "--batch-id", "some-id", "--wipe-all"]
        )
        assert result.exit_code == 1


class TestDateDistributionFixture:
    """Validates the fixture against FR-2a date distribution rules."""

    def test_email_timestamps_are_past(self):
        from datetime import datetime, timezone
        data = json.loads((FIXTURES / "valid_dataset.json").read_text())
        now = datetime(2026, 7, 3, 0, 0, 0, tzinfo=timezone.utc)
        for email in data["emails"]:
            dt = datetime.fromisoformat(email["timestamp"].replace("Z", "+00:00"))
            assert dt < now, f"Email {email['email_id']} has future timestamp: {dt}"


class TestGenerateLanguageSubdirs:
    @pytest.mark.parametrize("lang", ["en", "es", "ES"])
    def test_en_es_write_to_language_subfolder_with_dataset_copy(self, runner, tmp_path, lang):
        dataset = FIXTURES / "valid_dataset.json"
        result = runner.invoke(
            cli, ["generate", "--dataset", str(dataset), "--output-dir", str(tmp_path), "--language", lang]
        )
        assert result.exit_code == 0, result.output
        sub = tmp_path / lang.lower()
        for name in ("contacts.vcf", "contacts.csv", "events.ics", dataset.name):
            assert (sub / name).exists(), name
        assert (sub / dataset.name).read_bytes() == dataset.read_bytes()
        assert not (tmp_path / "contacts.vcf").exists()

    def test_fr_writes_to_output_root_without_dataset_copy(self, runner, tmp_path):
        result = runner.invoke(
            cli,
            ["generate", "--dataset", str(FIXTURES / "valid_dataset.json"), "--output-dir", str(tmp_path), "--language", "fr"],
        )
        assert result.exit_code == 0, result.output
        assert (tmp_path / "contacts.vcf").exists()
        assert not (tmp_path / "valid_dataset.json").exists()

    def test_dataset_already_in_subfolder_is_not_copied_onto_itself(self, runner, tmp_path):
        sub = tmp_path / "es"
        sub.mkdir()
        dataset = sub / "dataset.json"
        dataset.write_bytes((FIXTURES / "valid_dataset.json").read_bytes())
        result = runner.invoke(
            cli, ["generate", "--dataset", str(dataset), "--output-dir", str(tmp_path), "--language", "es"]
        )
        assert result.exit_code == 0, result.output


class TestInitCreds:
    def test_creates_file_with_pattern_and_mode_600(self, runner, tmp_path):
        result = runner.invoke(cli, ["init-creds", "--dir", str(tmp_path)], input="1234\nstg\n")
        assert result.exit_code == 0, result.output
        path = tmp_path / "mailbox_HID1234_stg.creds"
        assert path.exists()
        assert oct(path.stat().st_mode & 0o777) == "0o600"
        content = path.read_text()
        for key in ("server=", "username=", "password="):
            assert key in content

    def test_refuses_to_overwrite_existing_file(self, runner, tmp_path):
        path = tmp_path / "mailbox_HID1234_stg.creds"
        path.write_text("password=keep-me\n")
        result = runner.invoke(cli, ["init-creds", "--hid", "1234", "--env", "stg", "--dir", str(tmp_path)])
        assert result.exit_code == 1
        assert path.read_text() == "password=keep-me\n"
