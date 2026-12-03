"""scripts/secrets_scan.py: the secret-shaped string scan.

Every literal here that matches a pattern sits on a line with the marker, so the
export's scan of this file stays clean.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "secrets_scan", Path(__file__).resolve().parents[1] / "scripts" / "secrets_scan.py"
)
secrets_scan = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(secrets_scan)


def _scan(tmp_path, text, name="f.txt"):
    (tmp_path / name).write_text(text + "\n")
    return secrets_scan.scan(tmp_path, [name])


@pytest.mark.parametrize("line,kind", [
    ("-----BEGIN OPENSSH PRIVATE KEY-----", "private key"),  # not a secret
    ("-----BEGIN PGP PRIVATE KEY BLOCK-----", "private key"),  # not a secret
    ("url = https://discord.com/api/webhooks/123456/abc", "discord webhook"),  # not a secret
    ("key: sk-ant-" + "a" * 24, "anthropic key"),
    ("t = ghp_" + "a" * 24, "github token"),
    ("t = github_pat_" + "a" * 24, "github token"),
    ("k = AKIA" + "A" * 16, "aws key"),
    ("JOBHUB_SECRET=" + "f" * 64, "assigned secret"),
    ('DB_PASSWORD: "' + "p" * 20 + '"', "assigned secret"),
    ("API_KEY = '" + "k" * 16 + "'", "assigned secret"),
])
def test_finds(tmp_path, line, kind):
    assert _scan(tmp_path, line) == [("f.txt", 1, kind)]


@pytest.mark.parametrize("line", [
    "JOBHUB_SECRET=", "JOBHUB_PASSWORD=''", "JOBHUB_SECRET: ${JOBHUB_SECRET:?set it}",
    'export JOBWATCH_WEBHOOK="https://discord.com/api/webhooks/XXXXXXXX/XXXXXXXX"',
    "token = 'changeme'", "password = 'correct horse battery staple'",
    "JOBHUB_SECRET=" + "X" * 20,
    "JOBHUB_SECRET=your-secret-goes-here",
    "JOBHUB_SECRET=<paste a long value>",
    "STORAGE_KEY = 'jobhub_resume_backup_ok'",
    'const AUTOPILOT_KEY = "jobhub-autopilot-state";',
    "see `-----BEGIN` and `PRIVATE KEY-----` in the docs",
    "SECRET = os.environ['JOBHUB_SECRET_VALUE_LONG']",
    'LEGACY = {"FEED_WEBHOOK": "JOBWATCH_WEBHOOK"}',
    "X_WEBHOOK = JOBARR_FEED_WEBHOOK",
    "X_TOKEN = S3_BUCKET_NAME_X",
])
def test_ignores_placeholders(tmp_path, line):
    assert _scan(tmp_path, line) == []


def test_lowercase_run_without_separators_is_still_a_hit(tmp_path):
    assert _scan(tmp_path, "SESSION_KEY = '" + "k" * 20 + "'") == [("f.txt", 1, "assigned secret")]


def test_hex_with_separators_is_still_a_hit(tmp_path):
    assert _scan(tmp_path, "SESSION_KEY = 'ab12-" + "c" * 20 + "'") == [("f.txt", 1, "assigned secret")]


@pytest.mark.parametrize("name", ["DB_PASSWORD", "SESSION_SECRET", "AUTH_TOKEN", "JOBWATCH_WEBHOOK"])
def test_dash_joined_passphrase_is_a_hit_unless_a_key_name(tmp_path, name):
    assert _scan(tmp_path, name + " = '" + "-".join(["horse", "battery", "staple", "correct"]) + "'") == [
        ("f.txt", 1, "assigned secret")
    ]


def test_storage_key_shape_is_clean_under_key_suffix(tmp_path):
    assert _scan(tmp_path, "RESUME_BACKUP_KEY = '" + "-".join(["jobhub", "resume", "backup"]) + "'") == []


def test_lowercase_names_are_not_assigned_secrets(tmp_path):
    assert _scan(tmp_path, "my_secret = '" + "s" * 20 + "'") == []


def test_never_prints_the_value(tmp_path, capsys):
    value = "q" * 30
    (tmp_path / "f.txt").write_text("JOBHUB_SECRET=" + value + "\n")
    assert secrets_scan.main([str(tmp_path)]) == 1
    out = capsys.readouterr()
    assert "f.txt:1: assigned secret" in out.out
    assert value not in out.out + out.err


def test_clean_run_exits_zero(tmp_path, capsys):
    (tmp_path / "f.txt").write_text("hello\n")
    assert secrets_scan.main([str(tmp_path)]) == 0
    assert "secrets scan: clean (1 files)" in capsys.readouterr().out


def test_marked_lines_are_skipped_in_any_file(tmp_path):
    (tmp_path / "a.py").write_text("JOBHUB_SECRET=" + "f" * 40 + "  # not a secret\n")
    (tmp_path / "b.js").write_text("const x = 'sk-ant-" + "a" * 30 + "'; // not a secret\n")
    assert secrets_scan.scan(tmp_path, ["a.py", "b.js"]) == []


def test_binary_files_are_skipped(tmp_path):
    (tmp_path / "b.bin").write_bytes(b"\x00\x01JOBHUB_SECRET=" + b"f" * 40)
    assert secrets_scan.scan(tmp_path, ["b.bin"]) == []


@pytest.mark.parametrize("value", [
    "ABCDEF" + "0123456789" + "ABCDEF",  # uppercase hex
    "A1B2C3D4E5" + "F6A7B8C9D0",
    "JBSWY3DPEH" + "PK3PXPJBSWY3DP",  # base32
])
def test_uppercase_hex_and_base32_values_are_still_hits(tmp_path, value):
    assert _scan(tmp_path, "DB_PASSWORD=" + value) == [("f.txt", 1, "assigned secret")]
