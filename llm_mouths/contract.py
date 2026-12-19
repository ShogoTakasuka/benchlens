"""Reusable application integration checks using fake commands and HTTP only.

Pass make_registry(config_dict, **kw) and a test-owned temporary directory to
check_all or individual checks. No pytest dependency is required.
"""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from contextlib import contextmanager

from . import codes
from .login import CODEX_AUTH_ARGS


@contextmanager
def fake_cli(directory, kind, *, terminal, detached, parent_exits=False, failed=False, input_tokens=1):
    """A fake CLI whose descendant holds stdout and stderr open."""
    if kind not in ("claude", "chatgpt"):
        raise ValueError("kind must be claude or chatgpt")
    directory = Path(directory)
    pidfile = directory / "grandchild.pid"
    executable = directory / "fake-cli"
    if kind == "claude":
        events = [{"type": "system", "subtype": "init"},
                  {"type": "result", "result": "answer", "is_error": failed}]
    else:
        events = [{"type": "thread.started", "thread_id": "fake-thread"},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": "answer"}},
                  ({"type": "turn.failed", "error": {"message": "failure"}} if failed else
                   {"type": "turn.completed", "usage": {"input_tokens": input_tokens}})]
    executable.write_text(f'''#!{sys.executable}
import json, os, sys, time
from pathlib import Path
if sys.argv[1:] == ["--warm"]:
    raise SystemExit(0)
sys.stdin.read(1048576)
r, w = os.pipe()
pid = os.fork()
if pid == 0:
    os.close(r)
    if {detached!r}:
        os.setsid()
    os.write(w, b"ready")
    os.close(w)
    time.sleep(30)
    os._exit(0)
os.close(w)
os.read(r, 5)
os.close(r)
Path({str(pidfile)!r}).write_text(str(pid))
if {terminal!r}:
    for event in {events!r}:
        print(json.dumps(event), flush=True)
if not {parent_exits!r}:
    time.sleep(30)
''', encoding="utf-8")
    executable.chmod(0o700)
    # The first start of a newly written executable costs about 0.4 s on macOS (measured 2026-12-01; later starts
    # 0.014 s). The deadline counts from the spawn, so start it once here, outside the measured run.
    subprocess.run([str(executable), "--warm"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=30, check=True)
    try:
        yield str(executable), pidfile
    finally:
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def check_pipe_deadline(run, directory, kind, *, detached=False):
    """A pipe-holding grandchild cannot extend the startup-based deadline."""
    with fake_cli(directory, kind, terminal=False, detached=detached) as (exe, pidfile):
        start = time.monotonic()
        chunks = list(run(exe, 1.0))
        assert pidfile.exists() and pidfile.read_text()
        assert time.monotonic() - start < 2
        assert chunks[-1].code == codes.TIMEOUT


def check_terminal_no_wait(run, directory, kind, *, detached=False):
    """After a terminal event, return before the deadline despite open pipes."""
    with fake_cli(directory, kind, terminal=True, detached=detached) as (exe, _):
        start = time.monotonic()
        chunks = list(run(exe, 2.5))
        assert time.monotonic() - start < 1.5
        assert chunks[-1].kind == "done"
        assert "".join(c.text for c in chunks if c.kind == "text") == "answer"


def check_terminal_not_timeout(run, directory, kind, *, detached=False):
    """A completed answer survives cleanup even with a short timeout."""
    with fake_cli(directory, kind, terminal=True, detached=detached) as (exe, _):
        chunks = list(run(exe, 1.0))
        assert chunks[-1].kind == "done"
        assert all(c.code != codes.TIMEOUT for c in chunks)
        assert "".join(c.text for c in chunks if c.kind == "text") == "answer"


@contextmanager
def _isolated(directory):
    """Temporarily redirect homes and temporary files; no host credentials read."""
    import tempfile
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    names = ("HOME", "XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "ANTHROPIC_CONFIG_DIR")
    keys = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
            "CLAUDE_CONTRACT_SECRET", "CODEX_CONTRACT_SECRET")
    saved = {name: os.environ.get(name) for name in (*names, *keys)}
    previous = tempfile.tempdir
    try:
        for name in names:
            home = directory / name.lower()
            home.mkdir(exist_ok=True)
            os.environ[name] = str(home)
        for name in keys:
            os.environ[name] = "contract-secret-" + name
        tempfile.tempdir = str(directory)
        yield directory
    finally:
        tempfile.tempdir = previous
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _request(**kw):
    from . import LLMRequest, Message, make_rules
    return LLMRequest(lang=kw.pop("lang", "en"), system="Answer plainly.", messages=[Message("user", "Hello")],
                      rules=make_rules("Use the supplied material.", "contract-1", lang="en"), **kw)


def _run(registry, user="a", **kw):
    from . import Cancel
    return list(registry.stream("mouth", _request(**kw), Cancel(), user=user))


def _record(chunk, user):
    fields = {"mouth_id", "kind", "label", "model", "model_source", "command_version",
              "mouths_version", "rules_version", "rules_sha256", "elapsed_sec",
              "backend_session_id", "user", "config_version", "rules_placement"}
    record = chunk.meta["mouth"]
    assert fields <= record.keys()
    assert record["user"] == user and record["mouth_id"] == "mouth"
    assert record["config_version"] == 1
    from ._version import __version__
    assert record["mouths_version"] == __version__


def _check_location_env(env, kind, home):
    from . import login
    expected_home = login._os_home() if kind == "claude" and login._platform() == "darwin" else str(home)
    assert env["HOME"] == expected_home
    assert env["XDG_CONFIG_HOME"] == str(home / ".config")
    assert env["CLAUDE_CONFIG_DIR" if kind == "claude" else "CODEX_HOME"] == str(home)
    if kind == "claude":
        assert env["ANTHROPIC_CONFIG_DIR"] == str(home / ".config" / "anthropic")
    else:
        assert "ANTHROPIC_CONFIG_DIR" not in env


def _setup(make_registry, directory, kind, *, executable=None, **mouth_kw):
    """The integration forwards login_runner and openers to its Registry."""
    import json
    from subprocess import CompletedProcess
    from . import login
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    record = directory / "calls.jsonl"
    if executable is None:
        executable = directory / "fake-command"
        events = ([{"type": "system", "subtype": "init"},
                   {"type": "result", "result": "answer"}] if kind == "claude" else
                  [{"type": "thread.started", "thread_id": "contract-session"},
                   {"type": "item.completed", "item": {"type": "agent_message", "text": "answer"}},
                   {"type": "turn.completed", "usage": {"input_tokens": 1}}])
        executable.write_text(f'''#!{sys.executable}
import json, os, sys
from pathlib import Path
stdin = sys.stdin.read(1048576)
Path({str(directory / "delivery.json")!r}).write_text(json.dumps({{"args": sys.argv[1:], "stdin": stdin}}))
if {kind!r} == "chatgpt":
    assert any(sys.argv[i:i+2] == {list(CODEX_AUTH_ARGS)!r} for i in range(2, len(sys.argv)-1))
with Path({str(record)!r}).open("a") as stream:
    stream.write(json.dumps(dict(os.environ)) + "\\n")
for event in {events!r}:
    print(json.dumps(event), flush=True)
''', encoding="utf-8")
        executable.chmod(0o700)
    cfg = {"version": 1, "login_root": str(directory / "homes"), "mouths": [
        {"id": "mouth", "kind": kind, "model": "contract-model", "executable": str(executable),
         "confirmed": True, **mouth_kw}]}

    def login_runner(args, *, env, cwd, timeout):
        assert args[1:] == (["auth", "status"] if kind == "claude" else ["login", "status", *CODEX_AUTH_ARGS])
        assert Path(cwd).is_relative_to(directory.parent)
        assert timeout > 0
        own = "CLAUDE_CONFIG_DIR" if kind == "claude" else "CODEX_HOME"
        home = Path(env[own])
        assert home.parent.parent == Path(cfg["login_root"]) and home.name == "mouth"
        _check_location_env(env, kind, home)
        assert env[own] == str(home)
        assert {name for name in env if name.startswith(("CLAUDE_", "CODEX_"))} == {own}
        assert not any(name in env for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                                                 "GEMINI_API_KEY", "GOOGLE_API_KEY"))
        return CompletedProcess(args, 0 if (home / "logged-in").exists() else 1)

    registry = make_registry(cfg, login_runner=login_runner)
    def provision(user):
        home = login.location(cfg, user, "mouth", create=True)
        (home / "logged-in").touch()
        return home
    def calls():
        return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []
    return registry, provision, calls, cfg


def check_child_environment(make_registry, tmp_dir):
    """Both CLI integrations strip secrets and use only the requested user's home."""
    with _isolated(tmp_dir) as directory:
        for kind in ("claude", "chatgpt"):
            registry, provision, calls, _ = _setup(make_registry, directory / kind, kind)
            home = provision("a")
            assert _run(registry)[-1].kind == "done"
            assert len(calls()) == 1
            env = calls()[0]
            _check_location_env(env, kind, home)
            own = "CLAUDE_CONFIG_DIR" if kind == "claude" else "CODEX_HOME"
            assert env[own] == str(home)
            assert not any(name in env for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                                                     "GEMINI_API_KEY", "GOOGLE_API_KEY"))
            assert {name for name in env if name.startswith(("CLAUDE_", "CODEX_"))} == {own}
            assert not any(value.startswith("contract-secret-") for value in env.values())


def check_no_login(make_registry, tmp_dir):
    """Missing and logged-out homes cannot launch an inference command."""
    with _isolated(tmp_dir) as directory:
        for kind in ("claude", "chatgpt"):
            registry, provision, calls, _ = _setup(make_registry, directory / kind, kind)
            for exists in (False, True):
                if exists:
                    (provision("a") / "logged-in").unlink()
                row = registry.choices(user="a")[0]
                assert not row["available"] and row["reason"]["code"] == codes.NO_LOGIN_FOR_USER
                chunk = _run(registry)[-1]
                assert chunk.code == codes.NO_LOGIN_FOR_USER
                _record(chunk, "a")
                assert calls() == []


def check_user_isolation(make_registry, tmp_dir):
    """Different valid ids stay distinct; uppercase ids are rejected, never folded."""
    from .config import ConfigError
    import stat
    with _isolated(tmp_dir) as directory:
        for kind in ("claude", "chatgpt"):
            registry, provision, calls, cfg = _setup(make_registry, directory / kind, kind)
            b = provision("b")
            assert _run(registry)[-1].code == codes.NO_LOGIN_FOR_USER
            assert calls() == []
            a = provision("a")
            assert a != b and not a.samefile(b)
            for user, home in (("a", a), ("b", b), ("a", a)):
                assert _run(registry, user)[-1].kind == "done"
                _check_location_env(calls()[-1], kind, home)
            for home in (Path(cfg["login_root"]), a.parent, b.parent, a, b, a / ".config", b / ".config"):
                assert stat.S_IMODE(home.stat().st_mode) == 0o700
            before = len(calls())
            try:
                _run(registry, "A")
            except ConfigError as exc:
                assert exc.code == codes.INVALID_USER_ID
            else:
                assert False, "uppercase user id was accepted"
            assert len(calls()) == before


def check_logout(make_registry, tmp_dir):
    """Component logout shares status runner isolation and skips missing homes."""
    from . import login
    with _isolated(tmp_dir) as directory:
        for kind in ("claude", "chatgpt"):
            _, provision, _, cfg = _setup(make_registry, directory / kind, kind)
            calls = []
            expected = directory / kind / "homes" / "a" / "mouth"

            def runner(args, *, env, cwd, timeout):
                assert env == login.environment(kind, expected)
                _check_location_env(env, kind, expected)
                assert not any(value.startswith("contract-secret-") for value in env.values())
                assert Path(cwd).is_dir() and not list(Path(cwd).iterdir())
                assert 0 < timeout <= login.LOGOUT_TIMEOUT
                calls.append(args[1:])
                return subprocess.CompletedProcess(args, 0)

            provision("b")
            assert login.logout(cfg, "a", "mouth", runner=runner) == {
                "exists": False, "status": "nothing_to_remove", "reason": None}
            assert not calls
            provision("a")
            assert login.logout(cfg, "a", "mouth", runner=runner) == {
                "exists": True, "status": "logged_out", "reason": None}
            assert calls == ([["auth", "status"], ["auth", "logout"]] if kind == "claude"
                             else [["login", "status", *CODEX_AUTH_ARGS], ["logout", *CODEX_AUTH_ARGS]])
            assert (directory / kind / "homes" / "b" / "mouth").is_dir()


def check_records(make_registry, tmp_dir):
    """All six mouths return the thirteen provenance fields, including errors."""
    with _isolated(tmp_dir) as directory:
        for kind in ("claude", "chatgpt"):
            registry, provision, _, _ = _setup(make_registry, directory / kind, kind)
            provision("a")
            chunks = _run(registry)
            assert chunks[-1].kind == "done"
            _record(chunks[-1], "a")
        for kind in ("gemini-api", "openai-api", "anthropic-api", "ollama"):
            def opener(*a, **kw):
                raise OSError("fake transport failure")
            cfg = {"version": 1, "mouths": [{"id": "mouth", "kind": kind, "model": "model",
                   "api_key_env": "OPENAI_API_KEY", "base_url": "https://contract.invalid"}]}
            registry = make_registry(cfg, openers={"mouth": opener})
            chunk = _run(registry, None)[-1]
            assert chunk.kind == "error"
            _record(chunk, None)


def check_images(make_registry, tmp_dir):
    """All six kinds reject invalid images before commands or HTTP can start."""
    from . import Image
    with _isolated(tmp_dir) as directory:
        png = Image("image/png", b"\x89PNG\r\n\x1a\n")
        cases = [(False, {}, [png], codes.IMAGES_UNSUPPORTED),
                 (True, {"max_count": 0}, [png], codes.IMAGES_TOO_MANY),
                 (True, {"max_image_bytes": 7}, [png], codes.IMAGE_TOO_LARGE),
                 (True, {"max_total_bytes": 7}, [png], codes.IMAGE_TOO_LARGE),
                 (True, {"mime_types": ["image/jpeg"]}, [png], codes.IMAGE_TYPE_UNSUPPORTED),
                 (True, {}, [Image("image/png", b"invalid")], codes.IMAGE_TYPE_UNSUPPORTED)]
        for kind in ("claude", "chatgpt", "gemini-api", "openai-api", "anthropic-api", "ollama"):
            for i, (images, limits, data, expected) in enumerate(cases):
                if kind in ("claude", "chatgpt"):
                    registry, provision, calls, _ = _setup(make_registry, directory / f"{kind}-{i}", kind,
                                                           images=images, image_limits=limits)
                    provision("a")
                else:
                    requests = []
                    def opener(request, **kw):
                        requests.append(request)
                        raise OSError("unexpected fake HTTP call")
                    registry = make_registry({"version": 1, "mouths": [{"id": "mouth", "kind": kind,
                        "model": "model", "images": images, "image_limits": limits,
                        "api_key_env": "OPENAI_API_KEY", "base_url": "https://contract.invalid"}]},
                        openers={"mouth": opener})
                    calls = lambda: requests
                chunk = _run(registry, images=data)[-1]
                assert chunk.code == expected
                assert calls() == []
                _record(chunk, "a")


def check_api_keys(make_registry, tmp_dir):
    """Keys travel in headers only and are redacted before errors reach the app."""
    import json
    with _isolated(tmp_dir):
        for kind, header in (("gemini-api", "x-goog-api-key"), ("openai-api", "authorization"),
                             ("anthropic-api", "x-api-key")):
            key = os.environ["OPENAI_API_KEY"]
            seen = []
            def opener(request, *, timeout):
                seen.append(request)
                raise OSError("raw failure " + key)
            registry = make_registry({"version": 1, "mouths": [{"id": "mouth", "kind": kind,
                "model": "model", "base_url": "https://contract.invalid", "api_key_env": "OPENAI_API_KEY"}]},
                openers={"mouth": opener})
            chunks = _run(registry, None)
            assert len(seen) == 1
            request = seen[0]
            headers = {k.lower(): v for k, v in request.header_items()}
            assert headers[header] == ("Bearer " + key if kind == "openai-api" else key)
            assert key not in request.full_url and key.encode() not in request.data
            assert key not in json.dumps([vars(chunk) for chunk in chunks])
            assert chunks[-1].kind == "error"

        # Providers must not be able to smuggle their received key into provenance.
        import io
        for kind in ("gemini-api", "openai-api", "anthropic-api", "ollama"):
            key = os.environ["OPENAI_API_KEY"]
            def echoed(request, *, timeout):
                if kind == "gemini-api":
                    payload = [{"modelVersion": key, "candidates": [{"content": {"parts": [{"text": "ok"}]},
                                "finishReason": "STOP"}]}]
                elif kind == "openai-api":
                    payload = [{"model": key, "choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}, "[DONE]"]
                elif kind == "anthropic-api":
                    payload = [{"type": "message_start", "message": {"model": key}},
                               {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                               {"type": "message_stop"}]
                else:
                    return io.BytesIO((json.dumps({"model": key, "done": True,
                                                   "message": {"content": "ok"}}) + "\n").encode())
                return io.BytesIO("".join("data: " + (item if isinstance(item, str) else json.dumps(item))
                                         + "\n\n" for item in payload).encode())
            registry = make_registry({"version": 1, "mouths": [{"id": "mouth", "kind": kind,
                "model": "model", "base_url": "https://contract.invalid", "api_key_env": "OPENAI_API_KEY"}]},
                openers={"mouth": echoed})
            chunk = _run(registry, None)[-1]
            assert chunk.kind == "done"
            assert key not in json.dumps(chunk.meta)
            assert chunk.meta["model"] == chunk.meta["model_info"]["model"] == chunk.meta["mouth"]["model"] == "model"
            assert chunk.meta["mouth"]["model_source"] == "requested"
            assert {"code": codes.REPORTED_VALUE_DROPPED, "args": {"field": "model"}} in chunk.meta["detail"]

        # OpenAI-compatible endpoints may intentionally have no authentication.
        seen = []
        def no_auth(request, *, timeout):
            seen.append(request)
            raise OSError("fake unauthenticated endpoint")
        registry = make_registry({"version": 1, "mouths": [{"id": "mouth", "kind": "openai-api",
            "model": "model", "base_url": "https://contract.invalid/v1"}]}, openers={"mouth": no_auth})
        _run(registry, None)
        assert len(seen) == 1
        assert "authorization" not in {k.lower() for k, _ in seen[0].header_items()}
        assert seen[0].full_url == "https://contract.invalid/v1/chat/completions"


def check_ai_off(make_registry, tmp_dir):
    """Empty and disabled configurations return empty choices and ai_off state."""
    with _isolated(tmp_dir):
        for mouths in ([], [{"id": "off", "kind": "ollama", "enabled": False}]):
            registry = make_registry({"version": 1, "mouths": mouths})
            assert registry.choices(user="a") == []
            assert registry.state() == {"code": codes.AI_OFF, "args": {}}


def check_cleanup(make_registry, tmp_dir):
    """Run all three cleanup checks for both CLI mouths and descendant groups."""
    with _isolated(tmp_dir) as directory:
        for kind in ("claude", "chatgpt"):
            for detached in (False, True):
                for check in (check_pipe_deadline, check_terminal_no_wait, check_terminal_not_timeout):
                    folder = directory / f"{kind}-{detached}-{check.__name__}"
                    folder.mkdir()
                    def run(executable, timeout):
                        registry, provision, _, _ = _setup(make_registry, folder, kind,
                                                           executable=executable, timeout=timeout)
                        provision("a")
                        return _run(registry)
                    check(run, folder, kind, detached=detached)


def check_login_poll(make_registry, tmp_dir):
    """Check waiting latency and repeatable terminal outcomes using a fake CLI."""
    from . import login
    with _isolated(tmp_dir) as directory:
        executable = directory / "fake-login"
        executable.write_text(f'''#!{sys.executable}
import sys, time
from pathlib import Path
if sys.argv[1:] == ["--warm"]:
    raise SystemExit(0)
if sys.argv[1:3] == ["login", "status"]:
    release = Path({str(directory / "release")!r})
    raise SystemExit(int(release.read_text()) if release.exists() else 1)
print("https://login.invalid/", flush=True)
print("AB12-CD345", flush=True)
release = Path({str(directory / "release")!r})
deadline = time.monotonic() + 30
while not release.exists() and time.monotonic() < deadline:
    time.sleep(.01)
raise SystemExit(int(release.read_text()) if release.exists() else 1)
''', encoding="utf-8")
        executable.chmod(0o700)
        subprocess.run([str(executable), "--warm"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=True)
        registry, provision, _, cfg = _setup(make_registry, directory / "registry", "chatgpt",
                                              executable=executable)
        provision("a")
        # Exercise the application's injected fake status runner, never a real CLI.
        assert registry.choices(user="a")[0]["available"]
        handle = login.start(cfg, "a", "mouth").handle
        try:
            started = time.monotonic()
            result = login.poll(handle, user="a")
            elapsed = time.monotonic() - started
            assert elapsed < 2
            assert result == {"exists": True, "status": "waiting", "reason": None}
        finally:
            login.cancel(handle)
        def terminal(handle, status, code=None):
            expected = {"exists": True, "status": status,
                        "reason": {"code": code, "args": {}} if code else None}
            for _ in range(3):
                assert login.poll(handle, user="a") == expected
            try:
                login.poll(handle, user="b")
            except login.LoginError as exc:
                assert exc.code == codes.LOGIN_USER_MISMATCH
            else:
                assert False, "terminal handle accepted a different user"
            try:
                login.finish(handle, user="a")
            except login.LoginError as exc:
                assert exc.code == codes.LOGIN_HANDLE_CLOSED
            else:
                assert False, "terminal handle accepted finish"
            login.cancel(handle)
            assert login.poll(handle, user="a") == expected
            assert handle._key not in login._active

        terminal(handle, "cancelled")
        release = directory / "release"
        for use_finish in (False, True):
            for exitcode in (0, 1):
                release.unlink(missing_ok=True)
                handle = login.start(cfg, "a", "mouth").handle
                try:
                    release.write_text(str(exitcode))
                    if use_finish:
                        try:
                            assert login.finish(handle, user="a")["status"] == "logged_in"
                            assert exitcode == 0
                        except login.LoginError as exc:
                            assert exitcode == 1 and exc.code == codes.LOGIN_FAILED
                    else:
                        deadline = time.monotonic() + 5
                        while handle.proc.poll() is None and time.monotonic() < deadline:
                            time.sleep(.01)
                        assert handle.proc.poll() is not None
                    terminal(handle, "failed" if exitcode else "logged_in",
                             codes.LOGIN_FAILED if exitcode else None)
                finally:
                    login.cancel(handle)
        release.unlink()
        handle = login.start(cfg, "a", "mouth").handle
        try:
            with handle._lock:
                handle.deadline = time.monotonic() - 1
            terminal(handle, "failed", codes.LOGIN_TIMEOUT)
        finally:
            login.cancel(handle)


def check_login_finish_waits_on_unknown(make_registry, tmp_dir):
    """A fake Claude success is retryable; status replies need no timed silence."""
    from subprocess import CompletedProcess
    from unittest.mock import patch
    from . import login
    with _isolated(tmp_dir) as directory:
        executable = directory / "fake-login"
        executable.write_text(f'''#!{sys.executable}
import os, sys
from pathlib import Path
assert sys.argv[1:] == ["auth", "login"]
print("https://login.invalid/", flush=True)
assert len(sys.stdin.read().splitlines()) == 1
(Path(os.environ["CLAUDE_CONFIG_DIR"]) / "saved").touch()
''', encoding="utf-8")
        executable.chmod(0o700)
        registry, provision, _, cfg = _setup(make_registry, directory / "registry", "claude",
                                             executable=executable)
        provision("a")
        assert registry.choices(user="a")[0]["available"]
        calls = []
        def runner(args, **kwargs):
            assert args[1:] == ["auth", "status"]
            assert (Path(kwargs["env"]["CLAUDE_CONFIG_DIR"]) / "saved").exists()
            calls.append(args)
            return CompletedProcess(args, 2 if len(calls) == 1 else 0)
        state = login.state
        def fake_status(*args, **kwargs):
            return state(*args, **{**kwargs, "runner": runner})
        handle = login.start(cfg, "a", "mouth").handle
        try:
            with patch.object(login, "state", fake_status):
                assert login.finish(handle, "contract-code", user="a") == {
                    "exists": True, "status": "waiting", "reason": None}
                assert not handle._closed and not handle._finishing
                assert login.poll(handle, user="a") == {
                    "exists": True, "status": "logged_in", "reason": None}
                assert len(calls) == 2
        finally:
            login.cancel(handle)


def check_login_failed_child_with_saved_login(make_registry, tmp_dir):
    """A failed child with saved login remains retryable on unknown status."""
    from subprocess import CompletedProcess
    from unittest.mock import patch
    from . import login
    with _isolated(tmp_dir) as directory:
        executable = directory / "fake-login"
        executable.write_text(f'''#!{sys.executable}
import os, sys
from pathlib import Path
assert sys.argv[1:] == ["auth", "login"]
print("https://login.invalid/", flush=True)
(Path(os.environ["CLAUDE_CONFIG_DIR"]) / "saved").touch()
raise SystemExit(1)
''', encoding="utf-8")
        executable.chmod(0o700)
        registry, provision, _, cfg = _setup(make_registry, directory / "registry", "claude",
                                             executable=executable)
        provision("a")
        assert registry.choices(user="a")[0]["available"]
        calls = []
        def runner(args, **kwargs):
            assert args[1:] == ["auth", "status"]
            assert (Path(kwargs["env"]["CLAUDE_CONFIG_DIR"]) / "saved").exists()
            calls.append(args)
            return CompletedProcess(args, 2 if len(calls) == 1 else 0)
        state = login.state
        def fake_status(*args, **kwargs):
            return state(*args, **{**kwargs, "runner": runner})
        handle = login.start(cfg, "a", "mouth").handle
        try:
            with patch.object(login, "state", fake_status):
                handle.proc.wait(timeout=5)
                handle._reader.join(5)
                assert not handle._reader.is_alive()
                assert handle.proc.returncode == 1
                assert login.poll(handle, user="a") == {
                    "exists": True, "status": "waiting", "reason": None}
                assert not handle._closed and not handle._finishing
                assert login.poll(handle, user="a") == {
                    "exists": True, "status": "logged_in", "reason": None}
                assert len(calls) == 2
        finally:
            login.cancel(handle)


def check_rules_delivery(make_registry, tmp_dir):
    """Inspect fake wire bodies and CLI input at each kind's required location."""
    import json
    from . import Cancel, Document, Message
    from .headings import text as heading
    with _isolated(tmp_dir) as directory:
        for kind, placement in ([("claude", "system"), ("chatgpt", "stdin_head")] +
                                [(kind, placement) for kind in ("ollama", "gemini-api", "openai-api", "anthropic-api")
                                 for placement in ("before_question", "system")]):
            req = _request(documents=[Document("note", "attachment")])
            req.messages = [Message("user", "earlier"), Message("assistant", "reply"),
                            Message("user", "Hello"), Message("assistant", "tail")]
            if kind in ("claude", "chatgpt"):
                target = directory / kind
                registry, provision, _, _ = _setup(make_registry, target, kind)
                provision("a")
                assert list(registry.stream("mouth", req, Cancel(), user="a"))[-1].kind == "done"
                wire = json.loads((target / "delivery.json").read_text())
                if kind == "claude":
                    args = wire["args"]
                    assert args[args.index("--system-prompt") + 1].startswith(req.rules_prefix)
                else:
                    assert wire["stdin"].startswith("# " + heading("instructions", req.lang) + "\n" + req.rules_prefix)
                continue
            captured = []
            def opener(http, **kw):
                captured.append(json.loads(http.data))
                raise OSError("fake transport ends after capture")
            registry = make_registry({"version": 1, "mouths": [{"id": "mouth", "kind": kind,
                "model": "model", "rules_placement": placement, "base_url": "https://contract.invalid", "api_key_env": "OPENAI_API_KEY"}]},
                openers={"mouth": opener})
            list(registry.stream("mouth", req, Cancel()))
            assert len(captured) == 1
            body = captured[0]
            if kind == "gemini-api":
                system = body["systemInstruction"]["parts"][0]["text"]
                messages = body["contents"]
                texts = [m["parts"][0]["text"] for m in messages]
            else:
                system = (body["system"] if kind == "anthropic-api" else
                          next(m["content"] for m in body["messages"] if m["role"] == "system"))
                messages = [m for m in body["messages"] if m["role"] != "system"]
                texts = [m["content"][0]["text"] if isinstance(m["content"], list) else m["content"]
                         for m in messages]
            assert (system.startswith(req.rules_prefix) if placement == "system"
                    else req.rules["text"] not in system)
            assert "Answer plainly." in system and "attachment" in system
            assert texts == ["earlier", "reply", (req.rules_prefix if placement == "before_question" else "") + "Hello", "tail"]


def check_model_choice(make_registry, tmp_dir):
    """All six mouths refuse an unlisted model before status, commands or HTTP."""
    with _isolated(tmp_dir) as directory:
        for kind in ("claude", "chatgpt", "gemini-api", "openai-api", "anthropic-api", "ollama"):
            invocations = []
            if kind in ("claude", "chatgpt"):
                def factory(config, **kw):
                    runner = kw["login_runner"]
                    def status(*args, **kwargs):
                        invocations.append(args)
                        return runner(*args, **kwargs)
                    return make_registry(config, **{**kw, "login_runner": status})
                registry, provision, calls, _ = _setup(
                    factory, directory / kind, kind,
                    model_choices=["contract-model", "alternate-model"])
                provision("a")
            else:
                def opener(request, **kw):
                    invocations.append(request)
                    raise OSError("unexpected fake HTTP call")
                registry = make_registry({"version": 1, "mouths": [{
                    "id": "mouth", "kind": kind, "model": "contract-model",
                    "model_choices": ["contract-model", "alternate-model"],
                    "api_key_env": "OPENAI_API_KEY", "base_url": "https://contract.invalid"}]},
                    openers={"mouth": opener})
                calls = lambda: []
            chunk = _run(registry, model="unlisted-input")[-1]
            assert chunk.kind == "error" and chunk.code == codes.MODEL_NOT_ALLOWED
            assert chunk.meta["args"] == {}
            assert invocations == [] and calls() == []
            assert "unlisted-input" not in repr(chunk)
            _record(chunk, "a")


def check_image_input_not_stopped(make_registry, tmp_dir):
    """ChatGPT image usage has no input-token ceiling and retains its usage."""
    from . import Image
    with _isolated(tmp_dir) as directory:
        with fake_cli(directory, "chatgpt", terminal=True, detached=False,
                      parent_exits=True, input_tokens=22587) as (exe, _):
            registry, provision, _, _ = _setup(make_registry, directory, "chatgpt", executable=exe)
            provision("a")
            chunk = _run(registry, images=[Image("image/png", b"\x89PNG\r\n\x1a\n")])[-1]
            assert chunk.kind == "done"
            assert chunk.meta["input_token_check"] == "skipped_images"
            assert chunk.meta["usage"]["input_tokens"] == 22587


def check_all(make_registry, tmp_dir):
    """Check an application's make_registry(config_dict, **kw), without pytest.

    Run serially: checks temporarily change process environment and tempfile's
    directory. Supply an empty test-owned directory. No real CLI or API is used.
    The factory forwards openers and login_runner; see README for the interface.
    """
    directory = Path(tmp_dir)
    for check in (check_child_environment, check_no_login, check_records, check_user_isolation,
                  check_images, check_image_input_not_stopped, check_model_choice, check_rules_delivery, check_api_keys, check_ai_off, check_cleanup, check_logout, check_login_poll, check_login_finish_waits_on_unknown,
                  check_login_failed_child_with_saved_login):
        check(make_registry, directory / check.__name__)
