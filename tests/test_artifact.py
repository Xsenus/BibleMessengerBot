from pathlib import Path
import tomllib

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_required_files_exist():
    required = [
        "Dockerfile",
        "docker-compose.yml",
        ".env.example",
        "install.sh",
        "sql/schema.sql",
        "data/books.json",
        "data/language_profiles.json",
        "app/bot/main.py",
        "app/worker/main.py",
        "app/web/main.py",
    ]
    assert all((ROOT / item).is_file() for item in required)


def test_compose_shape():
    data = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert {"postgres", "bootstrap", "bot", "worker", "admin"}.issubset(data["services"])
    assert data["services"]["admin"]["ports"]


def test_no_real_bot_token_in_example():
    text = (ROOT / ".env.example").read_text()
    assert "BOT_TOKEN=replace_me" in text
    assert not any(line.startswith("BOT_TOKEN=") and ":" in line for line in text.splitlines())


def test_new_install_defaults_to_all_open_and_keeps_narrow_profile_limit():
    example = (ROOT / ".env.example").read_text()
    installer = (ROOT / "install.sh").read_text()
    assert "BIBLE_PROFILE=all-open" in example
    assert "MAX_EDITIONS_PER_LANGUAGE=2" in example
    assert 'MAX_EDITIONS="${MAX_EDITIONS_PER_LANGUAGE:-2}"' in installer
    assert "MAX_EDITIONS_PER_LANGUAGE=${MAX_EDITIONS}" in installer


def test_release_versions_agree():
    from app import __version__
    from app.web.main import app

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert app.version == __version__ == project["project"]["version"] == version
    assert compose["services"]["bootstrap"]["image"] == f"bible-messenger-bot:{version}"


def test_offline_audit_rejects_stale_results_and_private_files(tmp_path, monkeypatch):
    import json

    from scripts import release_audit as audit

    evidence = tmp_path / 'runtime-evidence' / 'offline'
    evidence.mkdir(parents=True)
    (evidence / 'TESTS.xml').write_text('<testsuite><testcase name="old"/></testsuite>')
    (tmp_path / 'VERSION').write_text('0.0.1')
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/language_profiles.json').write_text('{"extended":[]}')
    (tmp_path / 'deploy').mkdir()
    (tmp_path / 'deploy/check.sh').touch()
    (tmp_path / 'node_modules').mkdir()
    (tmp_path / 'node_modules/ignored.sh').touch()
    (tmp_path / '.env.local').write_text('private-fixture')
    (tmp_path / '.env.dev.yml').write_text('[invalid private-fixture')
    (tmp_path / '.env.example').touch()

    def fake_command(name, args):
        return dict(name=name, status='passed', command=args)

    monkeypatch.setattr(audit, 'ROOT', tmp_path)
    monkeypatch.setattr(audit, 'EVIDENCE', evidence)
    monkeypatch.setattr(audit, 'command', fake_command)
    assert audit.main() == 1
    raw = (evidence / 'RELEASE-AUDIT.json').read_text(encoding='utf-8')
    assert 'private-fixture' not in raw
    report = json.loads(raw)
    checks = {row['name']: row for row in report['checks']}
    assert report['tests']['passed'] == 0 and checks['TESTS']['status'] == 'failed'
    assert [name for name in checks if name.startswith('SHELL-')] == ['SHELL-deploy-check']
    assert checks['JSON_YAML_PARSE_ONLY']['status'] == 'passed'
    assert set(checks['BASIC_SECRET_AND_PATH_SCAN']['matches']) == {'.env.local', '.env.dev.yml'}
