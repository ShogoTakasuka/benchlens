"""What the account-login command mouths (`claude -p`, `codex exec`) share: how a child process is started and stopped, and how
the question is handed over.

Rules (the same as for `claude -p`): no shell, the arguments are a list made only of fixed words and of the settings (never of
the user's text or the LLM's text), the question goes in through standard input, the child runs in an empty temporary
directory, it has a time limit, and the whole process group is stopped (so that grandchildren holding the pipes end too).
Every call hands over the whole conversation held by the application."""

from . import codes
from .redaction import scrub
from .headings import text as heading
import collections
import os
import signal
import shutil
import subprocess
import tempfile
import threading
import selectors
import time

from .base import Chunk, document_title

RETIRED_LOGIN_MESSAGE = (
    "Antigravity のログインの口は廃止した。Gemini は API の口を使う / "
    "The Antigravity login backend has been removed. Use the Gemini API backend."
)


def retired_executable_reason(path):
    # 書き間違いを捕まえる守りで、名前を変えた実行ファイルまでは防げない
    if isinstance(path, (str, os.PathLike)) and path:
        if any(os.path.basename(p).casefold().startswith(("agy", "antigravity"))
               for p in (os.fspath(path), os.path.realpath(path))):
            return RETIRED_LOGIN_MESSAGE
    return None


LOGIN_HINTS = ("invalid api key", "please run /login", "oauth", "authentication", "unauthenticated", "401", "not logged in",
               "not signed in", "sign in", "log in", "login", "credential")
QUOTA_HINTS = ("quota", "rate limit", "rate_limit", "usage limit", "exhausted", "429", "resource_exhausted", "capacity")


API_KEY_NAMES = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")


INHERITED_NAMES = frozenset({
    "PATH", "USER", "LOGNAME", "LANG", "TMPDIR",
    "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
})
LOCATION_NAMES = frozenset({"HOME", "XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "ANTHROPIC_CONFIG_DIR"})


def child_env(base=None, extra=None):
    """Inherit only named transport settings; locations are supplied explicitly."""
    env = {k: v for k, v in (os.environ if base is None else base).items() if k in INHERITED_NAMES}
    env.update({k: v for k, v in (extra or {}).items() if k in INHERITED_NAMES | LOCATION_NAMES})
    return env


def resolve_executable(cfg, default_name, search_paths):
    name = cfg.get("executable", default_name)
    if not isinstance(name, str) or not name:
        return None
    if os.path.isabs(name):
        candidates = [name]
    elif os.path.basename(name) == name:
        candidates = [os.path.join(os.fspath(path), name) for path in cfg.get("search_paths", search_paths)]
    else:
        return None
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return os.path.abspath(path)
    return None


def conversation_text(req):
    """The whole conversation the application holds, as one text (attachments first). The same shape for every command mouth."""
    if len(req.messages) <= 1 and not req.documents:
        return req.messages[-1].text if req.messages else ""
    docs = ""
    if req.documents:
        docs = "# " + heading("attachments", req.lang) + "\n\n" + "\n\n".join(f"## {document_title(d.name)}\n{d.text}" for d in req.documents) + "\n\n"
    lines = [(heading("user" if m.role == "user" else "assistant", req.lang) + ": ") + m.text for m in req.messages[:-1]]
    last = req.messages[-1].text if req.messages else ""
    head = "\n\n".join(lines)
    return docs + ((heading("history", req.lang) + ":\n" + head + "\n\n") if head else "") + heading("current", req.lang) + ":\n" + last


def full_prompt(req):
    """The instruction text and the conversation in one text (the commands have no separate, safe place for the system
    text in an argument: a long argument is visible in `ps`, so everything goes through standard input)."""
    if len(req.messages) <= 1 and not req.documents:
        return req.system + "\n\n" + conversation_text(req)
    return "# " + heading("instructions", req.lang) + "\n" + req.system + "\n\n# " + heading("conversation", req.lang) + "\n" + conversation_text(req).rstrip() + "\n"


def classify_failure(message, code):
    low = str(message).lower()
    if any(h in low for h in LOGIN_HINTS):
        return codes.LOGIN_EXPIRED
    if any(h in low for h in QUOTA_HINTS):
        return codes.QUOTA_EXCEEDED
    return codes.BACKEND_ERROR


MAX_STDOUT_LINE_BYTES = 1024 * 1024
MAX_STDOUT_BYTES = 64 * 1024 * 1024
MAX_STDERR_BYTES = 1024 * 1024


# The count of users of a private parent is kept under _parent_lock, but the side that gives a place back never waits for
# that lock: a stream that is collected by the garbage collector at any bytecode, also while this very thread holds the
# lock, would otherwise wait for itself. It writes its note in _parent_returned (an atomic append) and tries the lock
# without waiting; whoever holds the lock settles the notes before and after its own work.
_parent_lock = threading.Lock()
_parent_users = {}
_parent_returned = collections.deque()

# How many claude / codex commands run at one time. The commands that answer questions are counted per login home (one user
# and one mouth) and in all; the commands of the login operations (status, logout) per login home only. A command over the
# limit is not started and nobody waits for a place. The count is of the children that run now: it goes down when the
# child has been stopped, however it ended. The application may still throttle its requests: the limits only keep one
# user from filling the machine. Only the commands the component starts itself are counted (not a runner a caller passes).
COMMANDS_PER_LOGIN = 4
COMMANDS_TOTAL = 32
LOGIN_COMMANDS_PER_HOME = 3
# A place is a ticket in _command_tickets. Only taking a place waits for _command_lock (to count the tickets and add one).
# Giving a place back removes the ticket by itself, with no lock: a stream that is collected by the garbage collector at any
# bytecode, also while this very thread is inside _take_command, must not wait for the lock it holds. Giving back twice
# removes nothing the second time.
_command_lock = threading.Lock()
_command_tickets = {}


def _command_limits(cfg):
    """(per login home, in all) from a mouth's settings; the defaults when they are not set."""
    return (cfg.get("max_commands_per_login", COMMANDS_PER_LOGIN), cfg.get("max_commands_total", COMMANDS_TOTAL))


def _login_home(env):
    home = next(((env or {})[name] for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR") if (env or {}).get(name)), "")
    return os.path.realpath(home) if home else ""


def _take_command(kind, home, per_home, total=None):
    """A ticket for one more running command, or None when the limits are reached."""
    with _command_lock:
        held = list(_command_tickets.values())
        if sum(1 for ticket in held if ticket == (kind, home)) >= per_home or (
                total is not None and sum(1 for ticket in held if ticket[0] == kind) >= total):
            return None
        ticket = object()
        _command_tickets[ticket] = (kind, home)
        return ticket


def _drop_command(ticket):
    _command_tickets.pop(ticket, None)


def acquire_private_parent(env):
    """A directory for a child's temporary folders that no other account can write to; None when `env` names no login home.

    The default is the shared temporary directory. A tool that looks upwards from its working directory for a
    project root (codex looks for a ".git" folder) would then also look in /tmp, where another local account may
    have planted one. The login home of the user is private (0700, and only this application writes to its path), so the
    temporary folders are made inside it. A login home that cannot be used raises OSError: the work is not
    started in the shared directory instead. The folder is shared by the requests of one process that use the same home;
    it is removed when the last of them is done (the count and the removal are under one lock).
    """
    home = next((env[name] for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR") if (env or {}).get(name)), None)
    if home is None:
        return None
    if os.path.islink(home) or not os.path.isdir(home):
        raise OSError("the login home cannot hold temporary folders")
    parent = os.path.join(home, ".llm-mouths-run")
    with _parent_lock:
        try:
            _settle_parents()
            os.makedirs(parent, mode=0o700, exist_ok=True)
            os.chmod(parent, 0o700)
            _parent_users[parent] = _parent_users.get(parent, 0) + 1
        finally:
            _settle_parents()
    return parent


def _settle_parents():
    """With _parent_lock held: take the places that were given back and remove a parent nobody uses any more."""
    while _parent_returned:
        parent = _parent_returned.popleft()
        count = _parent_users.get(parent, 1) - 1
        if count > 0:
            _parent_users[parent] = count
            continue
        _parent_users.pop(parent, None)
        try:
            os.rmdir(parent)       # only when nothing else is in it
        except OSError:
            pass


def release_private_parent(parent):
    if not parent:
        return
    _parent_returned.append(parent)
    if _parent_lock.acquire(blocking=False):        # busy: the holder (or the next user) settles the note
        try:
            _settle_parents()
        finally:
            _parent_lock.release()


class PrivateTemp:
    """A temporary folder inside the private parent of the login home in `env` (the shared temporary directory when there is none)."""

    def __init__(self, prefix, env):
        self._parent = acquire_private_parent(env)
        try:
            self._directory = tempfile.TemporaryDirectory(prefix=prefix, dir=self._parent)
        except BaseException:
            release_private_parent(self._parent)
            raise
        self.name = self._directory.name
        self._done = False

    def cleanup(self):
        if not self._done:
            self._done = True
            self._directory.cleanup()
            release_private_parent(self._parent)

    def __enter__(self):
        return self.name

    def __exit__(self, *exc):
        self.cleanup()
        return False


class Child:
    """A process group with deadline-aware pipe reads. Use as a context manager."""

    def __init__(self, cmd, stdin_text, *, timeout, env=None, cancel=None, name="command", limits=None):
        self.cmd, self.stdin_text, self.timeout, self.env, self.cancel, self.name = cmd, stdin_text, timeout, env, cancel, name
        self._limits, self._place = limits or (COMMANDS_PER_LOGIN, COMMANDS_TOTAL), None
        self.proc, self.timed_out, self.err_buf, self.error = None, False, [], None
        self._tmp = self._selector = self._writer = None
        self._active = False
        self._kill_lock = threading.Lock()
        self._signalled = False

    def kill(self):
        # The group may still contain grandchildren after the leader has exited, so it is signalled at least once.
        # After that, once the leader has been reaped, its pid may be given to another process: no later call may
        # use it (a consumer can stay suspended between the exit and the end of the context).
        # Disable this callback before releasing the context to avoid stale pids.
        with self._kill_lock:
            if not self._active:
                return
            if self.proc.returncode is not None and self._signalled:
                return
            self._signalled = True
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass

    def __enter__(self):
        ticket = _take_command("run", _login_home(self.env), *self._limits)
        if ticket is None:
            self.error = Chunk("error", f"{self.name} を同時に動かせる数の上限に達している", codes.COMMANDS_BUSY, {"args": {}})
            return self
        self._place = ticket
        try:
            return self._start()
        except BaseException:
            # A start that failed half way (no thread for the writer, for example) may have left a running child:
            # stop it and release what it holds, exactly as the end of the context does, before the place is given back.
            try:
                self.__exit__(None, None, None)
            except Exception:
                pass
            self._give_back()
            raise

    def _give_back(self):
        ticket, self._place = self._place, None
        if ticket is not None:
            _drop_command(ticket)

    def _start(self):
        try:
            self._tmp = PrivateTemp("llm-mouths-cmd-", self.env)
            self.cwd = self._tmp.name
            self._home_tmp = PrivateTemp("llm-mouths-home-", self.env)
        except OSError as exc:
            self.error = Chunk("error", f"{self.name} を起動できません", codes.SPAWN_FAILED, {"detail": scrub(f"{self.name} を起動できない: {exc}")})
            return self
        self.env = child_env(extra=self.env)
        if "HOME" not in self.env:
            self.env.update(HOME=self._home_tmp.name, XDG_CONFIG_HOME=self._home_tmp.name)
        try:
            cmd = self.cmd(self.cwd) if callable(self.cmd) else self.cmd
            resolved = shutil.which(cmd[0], path=os.pathsep.join(os.get_exec_path(self.env)))
            reason = retired_executable_reason(cmd[0]) or retired_executable_reason(resolved)
            if reason:
                self.error = Chunk("error", reason, codes.BACKEND_UNAVAILABLE)
                return self
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         cwd=self.cwd, env=self.env, start_new_session=True, bufsize=0)
        except OSError as exc:
            self.error = Chunk("error", f"{self.name} を起動できません", codes.SPAWN_FAILED, {"detail": scrub(f"{self.name} を起動できない: {exc}")})
            return self
        self.deadline = time.monotonic() + self.timeout
        self._active = True
        if self.cancel is not None:
            self.cancel.register(self.kill)
        self._selector = selectors.DefaultSelector()
        for pipe in (self.proc.stdout, self.proc.stderr):
            os.set_blocking(pipe.fileno(), False)
            self._selector.register(pipe, selectors.EVENT_READ)

        def write_input():
            try:
                # Raw FileIO.write may return a partial write.
                data = memoryview(self.stdin_text.encode("utf-8"))
                while data:
                    n = self.proc.stdin.write(data)
                    data = data[n:]
            except OSError:
                pass
            finally:
                self.proc.stdin.close()

        self._writer = threading.Thread(target=write_input, daemon=True)
        self._writer.start()
        return self

    def lines(self):
        pending = bytearray()
        total = stderr_bytes = 0
        while self._selector.get_map():
            if self.cancel is not None and self.cancel.is_set():
                self.kill()
                return
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                self.timed_out = True
                self.kill()
                return
            ended = self.proc.poll() is not None
            if ended:
                self.kill()
            ready = self._selector.select(0 if ended else min(remaining, 0.02))
            if not ready and ended:
                break  # A detached descendant may own a pipe. Do not await EOF.
            for key, _ in ready:
                pipe = key.fileobj
                try:
                    data = os.read(pipe.fileno(), 65536)
                except BlockingIOError:
                    continue
                if not data:
                    self._selector.unregister(pipe)
                    continue
                if pipe is self.proc.stderr:
                    keep = data[:max(0, MAX_STDERR_BYTES - stderr_bytes)]
                    if keep:
                        self.err_buf.append(keep)
                        stderr_bytes += len(keep)
                else:
                    total += len(data)
                    if total > MAX_STDOUT_BYTES:
                        self.error = Chunk("error", code=codes.RESPONSE_TOO_LARGE,
                                           meta={"args": {"limit": MAX_STDOUT_BYTES}})
                        self.kill()
                        return
                    start = 0
                    while start < len(data):
                        end = data.find(b"\n", start)
                        end = len(data) if end < 0 else end + 1
                        if len(pending) + end - start > MAX_STDOUT_LINE_BYTES:
                            self.error = Chunk("error", code=codes.RESPONSE_TOO_LARGE,
                                               meta={"args": {"limit": MAX_STDOUT_LINE_BYTES}})
                            self.kill()
                            return
                        pending.extend(data[start:end])
                        if pending.endswith(b"\n"):
                            yield bytes(pending)
                            pending.clear()
                        start = end
        if pending:
            yield bytes(pending)

    def finish(self, *, completed=False):
        """Stop the group without waiting for pipe EOF; preserve a terminal answer."""
        if not completed and self.proc.poll() is None:
            while self.proc.poll() is None:
                if self.cancel is not None and self.cancel.is_set():
                    break
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    self.timed_out = True
                    break
                try:
                    self.proc.wait(timeout=min(remaining, 0.02))
                except subprocess.TimeoutExpired:
                    pass
        self.kill()
        try:
            self.proc.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            pass
        if self.proc.returncode is not None:
            self._give_back()         # the child is stopped and collected: a reader that stops here keeps no place
        # A terminal protocol event defines the outcome, including when cleanup
        # has to kill a leader which has not yet exited.
        return (0 if completed else self.proc.returncode), b"".join(self.err_buf).decode("utf-8", "replace")

    def __exit__(self, *exc):
        try:
            if self.proc is not None:
                self.kill()
                try:
                    self.proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
                with self._kill_lock:
                    self._active = False
                if self.cancel is not None:
                    self.cancel.unregister(self.kill)
                if self._selector is not None:
                    self._selector.close()
                self.proc.stdout.close()
                self.proc.stderr.close()
                # A detached descendant can hold stdin too. Never wait for its writer
                # or close a buffered pipe from another thread during a blocked write.
                if self._writer is None or not self._writer.is_alive():
                    self.proc.stdin.close()
            if self._tmp is not None:
                self._tmp.cleanup()
            if hasattr(self, "_home_tmp"):
                self._home_tmp.cleanup()
        finally:
            self._give_back()
        return False
