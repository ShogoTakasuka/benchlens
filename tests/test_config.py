"""Startup configuration guards: placeholder / weak JWT_SECRET is refused."""

import os
from pathlib import Path
import subprocess
import sys

import pytest
from llm_mouths import ConfigError

import llm_registry

from main import _validate_secret
from conftest import OLLAMA_MOUTH


@pytest.mark.parametrize("bad", ["", "   ", "your-secret-key", "YOUR-SECRET-KEY",
                                 "changeme", "default_insecure_secret_for_local_dev"])
def test_placeholder_secret_is_refused(bad):
    with pytest.raises(SystemExit) as e:
        _validate_secret(bad)
    assert "JWT_SECRET" in str(e.value)


def test_short_secret_is_accepted_with_warning(caplog):
    """Existing deployments may have short secrets; changing them would break
    decryption of stored API keys, so this must not be fatal."""
    import logging
    with caplog.at_level(logging.WARNING):
        _validate_secret("tooshort")
    assert "shorter than 16" in caplog.text


def test_strong_secret_is_accepted():
    _validate_secret("a" * 16)
    _validate_secret("3f9c1e2b7d4a8f0c5e6b1a2d3c4f5e6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e")


def test_missing_secret_gives_actionable_message(monkeypatch, tmp_path):
    """Importing the app with no JWT_SECRET must not dump a raw pydantic traceback."""
    import subprocess, sys, os
    env = {k: v for k, v in os.environ.items() if k != "JWT_SECRET"}
    env["PYTHONPATH"] = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
    r = subprocess.run([sys.executable, "-c", "import main"], env=env, cwd=str(tmp_path),
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0
    assert "JWT_SECRET is not set" in (r.stderr + r.stdout)
    assert "ValidationError" not in (r.stderr + r.stdout)


def import_main(tmp_path, **llm_env):
    env = {name: value for name, value in os.environ.items() if not name.startswith("LLM_")}
    env.update(llm_env, PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    return subprocess.run(
        [sys.executable, "-c", "import main"], cwd=tmp_path, env=env,
        capture_output=True, text=True, timeout=20,
    )


@pytest.mark.parametrize("source", [
    'raise ImportError("missing dependency details")',
    '__version__ = "1.0.0.dev2"',
])
def test_missing_or_wrong_llm_mouths_stops_before_settings(tmp_path, monkeypatch, source):
    (tmp_path / "llm_mouths.py").write_text(source)
    monkeypatch.delenv("JWT_SECRET")
    result = import_main(tmp_path)
    assert result.returncode == 1
    english, japanese = result.stderr.strip().splitlines()
    assert "Get a fresh copy of BenchLens" in english
    assert "BenchLens を取り直す" in japanese
    for line in (english, japanese):
        assert "llm-mouths 1.0.0.dev21" in line
        assert "llm_mouths/" in line
        assert "docker compose up -d --build" in line
    assert "JWT_SECRET" not in result.stderr and "dependency details" not in result.stderr


@pytest.mark.parametrize("name,value,fix", [
    ("LLM_PROVIDER", "antigravity", "LLM_KIND"),
    ("LLM_CLI_HOME", "/private/old", "LLM_LOGIN_ROOT"),
    ("LLM_CLI_MODEL", "old-model", "LLM_MODEL"),
    ("LLM_ENABLED", "old-enabled-value", "enabled"),
    ("LLM_API_KEY", "old-private-key", "LLM_API_KEY_ENV"),
])
def test_legacy_llm_configuration_stops_startup(tmp_path, name, value, fix):
    result = import_main(tmp_path, LLM_CONFIG="/missing", **{name: value})
    assert result.returncode == 1
    assert "config_legacy_env" in result.stderr
    assert name in result.stderr and fix in result.stderr
    assert "Traceback" not in result.stderr and value not in result.stderr
    english, japanese = result.stderr.strip().splitlines()
    assert english.isascii() and name in english and fix in english and "Correction:" in english
    assert "直し方" in japanese and fix in japanese


def test_startup_lists_all_legacy_environment_names(tmp_path):
    result = import_main(tmp_path, LLM_CONFIG="/missing", LLM_ENABLED="", LLM_API_KEY="private-key")
    assert result.returncode == 1
    assert "config_read_failed" not in result.stderr
    en_enabled, en_key, ja_enabled, ja_key = result.stderr.strip().splitlines()
    for line in (en_enabled, ja_enabled):
        assert "LLM_ENABLED" in line and "enabled" in line
    for line in (en_key, ja_key):
        assert "LLM_API_KEY" in line and "LLM_API_KEY_ENV" in line
    assert "private-key" not in result.stderr


@pytest.mark.parametrize("settings,fix", [
    ({"LLM_KIND": "codex"}, "LLM_KIND=codex is retired. Use LLM_KIND=chatgpt."),
    ({"LLM_KIND": "ollama", "LLM_IMAGES": "yes"}, "LLM_IMAGES must be true or false."),
])
def test_startup_prints_specific_english_config_correction(tmp_path, settings, fix):
    result = import_main(tmp_path, **settings)
    assert result.returncode == 1
    english, japanese = result.stderr.strip().splitlines()
    assert fix in english
    assert "直し方" in japanese


@pytest.mark.parametrize("kind", ["antigravity", "agy", "olama"])
def test_retired_or_unknown_kind_stops_startup(tmp_path, kind):
    result = import_main(tmp_path, LLM_KIND=kind)
    assert result.returncode == 1
    expected = "config_unknown_kind" if kind == "olama" else "retired_kind"
    assert expected in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("source", ["direct", "symlink"])
def test_removed_cli_path_stops_startup(tmp_path, source):
    marker = tmp_path / "started"
    executable = tmp_path / "agy"
    executable.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n")
    executable.chmod(0o700)
    link = tmp_path / "claude"
    link.symlink_to(executable)
    cli_path = executable if source == "direct" else link
    result = import_main(tmp_path, LLM_KIND="claude", LLM_CLI_PATH=str(cli_path),
                         LLM_LOGIN_ROOT=str(tmp_path / "homes"))
    assert result.returncode == 1
    assert "retired_kind" in result.stderr and "Traceback" not in result.stderr
    assert not marker.exists()


@pytest.mark.parametrize("settings,code", [
    ({"LLM_KIND": "ollama", "LLM_TIMEOUT": "not-a-number"}, "config_invalid"),
    ({"LLM_CONFIG": "/missing"}, "config_read_failed"),
    ({"LLM_CLI_PATH": "/bin/example", "LLM_PROVIDER": "claude"}, "config_legacy_env"),
    ({"LLM_LOGIN_ROOT": "relative"}, "login_path_unsafe"),
])
def test_invalid_llm_configuration_stops_startup(tmp_path, settings, code):
    result = import_main(tmp_path, **settings)
    assert result.returncode == 1
    english, japanese = result.stderr.strip().splitlines()
    assert code in english and english.isascii() and "Correction:" in english
    assert "直し方" in japanese
    assert "Traceback" not in result.stderr


def test_llm_dotenv_values_are_overlaid_by_process_environment(tmp_path, monkeypatch):
    env_file = tmp_path / "test-settings"
    env_file.write_text("LLM_KIND=ollama\nLLM_MODEL=file-model\nLLM_TIMEOUT=35\nOTHER_KEY=value\n")
    monkeypatch.setenv("LLM_MODEL", "process-model")
    registry = llm_registry.configure(env_file=env_file)
    assert registry.get("ollama").cfg["model"] == "process-model"
    assert registry.get("ollama").cfg["timeout"] == 35
    assert registry.default == "ollama"
    assert not hasattr(__import__("main").settings, "llm_url")


def test_reads_registry_from_config_json(tmp_path, monkeypatch):
    config_file = tmp_path / "mouths.json"
    config_file.write_text('{"version":1,"mouths":[{"id":"local","kind":"ollama"}],"default":"local"}')
    monkeypatch.setenv("LLM_CONFIG", str(config_file))
    monkeypatch.setenv("LLM_IMAGES", "ignored by JSON configuration")
    registry = llm_registry.configure()
    assert registry.default == "local"
    assert registry.get("ollama") is None


@pytest.mark.parametrize("value,enabled", [("true", True), ("false", False)])
def test_ollama_short_form_sets_default_and_images(monkeypatch, value, enabled):
    monkeypatch.setenv("LLM_IMAGES", value)
    registry = llm_registry.configure()
    assert registry.default == "ollama"
    assert registry.get("ollama").can_images() is enabled


@pytest.mark.parametrize("defaults", [None, {}])
@pytest.mark.parametrize("use_environment", [False, True])
def test_app_configuration_rejects_explicit_defaults(defaults, use_environment):
    config = None if use_environment else {"version": 1, "mouths": [OLLAMA_MOUTH]}
    with pytest.raises(ConfigError) as exc:
        llm_registry.configure(config, defaults=defaults)
    assert exc.value.code == "config_legacy_key"
    assert exc.value.args_["field"] == "defaults"


@pytest.mark.parametrize("fallback", [None, {}])
def test_app_configuration_rejects_task_fallback(configure_llm, fallback):
    with pytest.raises(ConfigError) as exc:
        configure_llm([{**OLLAMA_MOUTH, "task_fallback": fallback}])
    assert exc.value.code == "config_legacy_key"
    assert exc.value.args_["field"] == "task_fallback"
