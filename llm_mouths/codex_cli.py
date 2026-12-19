"""アカウントのログインで Codex(codex exec)を呼び、ChatGPT と話す口(API キーなし)。

利用者の設定は --ignore-user-config、約束事は --ignore-rules で読まない。
ログインは CODEX_HOME のまま使う。project_doc_max_bytes=0 で AGENTS.md を読まず、
--disable の一覧(設定で変更可)で道具を外す。検索なし、読み取り専用のサンドボックス、
空の一時フォルダ、--ephemeral で呼び、問いは標準入力(-)で渡す。

codex 0.169.0 の debug prompt-input を一時的な CODEX_HOME で調べると、シェルは消えるが
exec(JavaScript の枠)、apply_patch、MCP の資源の読み出し、複数エージェントの道具は宣言される。
組み込みの文章は約 58,000 字。道具を全部は外せないので、使用した項目が出たら返事を使わず止め、
文だけの要求では、入力量が組み込みの枠と送った文の見積もりを超えても止める。

2026-11-29 に本物の codex で確かめた: 以下の出力の形は文書どおりで、--ignore-user-config を付けた
1 行の問いは input_tokens 10005、標準エラーは空だった。未確認なのは利用者の AGENTS.md を置いた時との差と、
--ephemeral で履歴に残らないか。
  {"type":"thread.started","thread_id":".."}  {"type":"turn.started"}
  {"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":".."}}
  {"type":"turn.completed","usage":{"input_tokens":..,"cached_input_tokens":..,"output_tokens":..}}
失敗の形は文書にある turn.failed / error を読む。
確認済みとして設定に `"confirmed": true` を入れるまで、口は使えない(既定 false)。
"""

from . import codes
import json
import os
import tempfile
from contextlib import closing

from .base import IMAGE_EXTENSIONS, Backend, Chunk, TOKENS_PER_CHAR_ESTIMATE, pick_task_model, validate_task_models
from .claude_cli import init_leaks
from .cli_common import Child, PrivateTemp, _command_limits, classify_failure, full_prompt

DISABLE_FEATURES = ("shell_tool", "unified_exec", "apps", "plugins", "multi_agent", "browser_use", "browser_use_external", "computer_use",
                    "image_generation", "view_image", "hooks", "skill_search", "sleep_tool", "in_app_browser", "goals", "tool_suggest")

QUIET_ITEMS = ("agent_message", "reasoning", "error", "todo_list")       # item types that are not a use of a tool


class CodexCliBackend(Backend):
    type = "codex"
    external = True
    transport = "command"
    kind = "command"

    def __init__(self, id, label, cfg):
        super().__init__(id, label, cfg)
        validate_task_models(cfg)
        self.model = cfg.get("model")
        self.timeout = float(cfg.get("timeout", 900))
        self.confirmed = bool(cfg.get("confirmed", False))
        self.factor = float(cfg.get("input_token_factor", 2.0))
        # 2026-11-29 に本物の codex で確認: 1 行の問いで input_tokens 10005。
        self.slack = int(cfg.get("input_token_slack", 11000))
        self.disable = tuple(cfg.get("disable_features", DISABLE_FEATURES))

    def login_location(self):
        return "per_user"

    def models(self):
        return {task: pick_task_model(self.cfg, task) or "(指定なし)"
                for task in dict.fromkeys(["chat", *self.cfg.get("models", {})])}

    def blocked_reason(self, short=False):
        missing = self.executable_reason(short)
        if missing:
            return missing
        if not self.confirmed:
            return ("使えない: ツールと利用者の約束事を外せたことを、本物のコマンドでまだ確かめていない"
                    "(確かめたら設定の \"confirmed\": true で使える。手順は README)")
        return None

    def _checked(self):
        r = self.blocked_reason()
        if r:
            return False, self.blocked_reason(short=True), r
        note = ("モデルは指定した名前を記録(コマンドは返さない)" if any(v != "(指定なし)" for v in self.models().values())
                else "モデルの名前はコマンドが返さない。設定で指定すると来歴に残る")
        return True, "ログインが切れていると呼んだ時に分かる。" + note, "ログインが切れていると呼んだ時に分かる。" + note

    def command(self, cwd, schema=None, task="chat", *, files=(), attachment_dir=None, image_request=False, request=None):
        from .login import CODEX_AUTH_ARGS
        cmd = [self.exe, "exec", *CODEX_AUTH_ARGS, "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
               "--color", "never", "-s", "read-only", "-C", cwd, "-c", "project_doc_max_bytes=0", "-c", 'web_search="disabled"']
        for f in self.disable:
            cmd += ["--disable", str(f)]
        model = self.chosen_model(request, task=task, images=image_request)
        if model:
            cmd += ["-m", str(model)]
        if schema is not None and self.cfg.get("structured", False):
            path = os.path.join(attachment_dir or cwd, "schema.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(schema, fh, ensure_ascii=False)
            cmd += ["--output-schema", path]
        cmd += [str(a) for a in self.cfg.get("extra_args", [])]
        for path in files:
            cmd += ["-i", path]
        cmd.append("-")
        return cmd

    def _stream(self, req, cancel, mi):
        # A sibling directory keeps attachments and schema out of the empty child cwd.
        try:
            input_dir = PrivateTemp("llm-mouths-input-", getattr(self, '_login_env', None))
        except OSError:
            yield Chunk("error", "codex を起動できません", codes.SPAWN_FAILED, {"detail": "login home cannot hold temporary folders"})
            return
        with input_dir as directory:
            files = []
            for index, image in enumerate(req.images):
                path = os.path.join(directory, f"image{index}.{IMAGE_EXTENSIONS[image.mime]}")
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(image.data)
                files.append(path)
            terminal = None
            with closing(self._stream_with_files(req, cancel, mi, files, directory)) as chunks:
                for chunk in chunks:
                    if chunk.kind in ("done", "error"):
                        terminal = chunk
                        break
                    yield chunk
        if terminal is not None:
            yield terminal

    def _stream_with_files(self, req, cancel, mi, files, directory):
        unavailable = self.unavailable_chunk()
        if unavailable:
            yield unavailable
            return
        prompt = full_prompt(req)
        from .headings import text as heading
        start = ("# " + heading("instructions", req.lang) + "\n"
                 if len(req.messages) > 1 or req.documents else "")
        if not prompt.startswith(start + req.rules_prefix):
            yield Chunk("error", code=codes.RULES_NOT_DELIVERED)
            return
        with Child(lambda cwd: self.command(cwd, req.schema, req.task, files=files, attachment_dir=directory, image_request=bool(req.images), request=req), prompt, timeout=self.request_timeout(req), env=self._login_env, cancel=cancel, name="codex",
                   limits=_command_limits(self.cfg)) as ch:
            if ch.error:
                yield ch.error
                return
            thread_id, messages, usage, failure, tool_items = None, [], None, None, []
            completed = False
            for raw in ch.lines():
                if cancel.is_set():
                    return
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                t = obj.get("type")
                if t == "thread.started":
                    thread_id = obj.get("thread_id") or thread_id
                    leaks = init_leaks(obj, ch.cwd)
                    if leaks:
                        ch.kill()
                        yield Chunk("error", "codex の起動の行に設定の漏れがある(" + "、".join(leaks) + ")", codes.USER_CONFIG_LOADED, {"session_id": thread_id})
                        return
                elif t in ("item.started", "item.completed", "item.updated"):
                    item = obj.get("item") if isinstance(obj.get("item"), dict) else {}
                    kind = item.get("type")
                    if kind not in QUIET_ITEMS:
                        tool_items.append(str(kind))
                        ch.kill()
                        yield Chunk("error", "codex が道具を使った疑い。返事は使わずに止めた", codes.TOOL_ATTEMPTED,
                                    {"session_id": thread_id})
                        return
                    if t == "item.completed" and kind == "agent_message" and isinstance(item.get("text"), str):
                        messages.append(item["text"])
                elif t == "turn.completed":
                    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
                    if isinstance(usage.get("reasoning_output_tokens"), int):
                        mi["thinking_tokens"] = usage["reasoning_output_tokens"]
                    completed = True
                    break
                elif t == "turn.failed":
                    failure = ((obj.get("error") or {}).get("message") if isinstance(obj.get("error"), dict) else None) or "turn.failed"
                    completed = True
                    break
                elif t == "error" and failure is None:
                    failure = str(obj.get("message") or "error")
            code, err = ch.finish(completed=completed)
            if cancel.is_set():
                return
            if ch.error:
                yield ch.error
                return
            if ch.timed_out:
                yield Chunk("error", f"codex が {self.request_timeout(req):g} 秒で終わらなかった", codes.TIMEOUT, {"session_id": thread_id})
                return
            if usage is not None and not thread_id and not failure and code == 0:
                yield Chunk("error", "codex の出力に thread.started の行が無い。返事は使わずに止めた", codes.USER_CONFIG_LOADED)
                return
            if usage is None or failure or code != 0:
                msg = failure or err.strip() or f"終了コード {code}"
                kind = classify_failure(str(msg) + err, code)
                text = {codes.LOGIN_EXPIRED: "codex のログインが切れている。 `codex login` をやり直す",
                        codes.QUOTA_EXCEEDED: "codex(ChatGPT)の使用量の上限に達した"}.get(kind, "codex が失敗した")
                yield Chunk("error", text, kind, {"session_id": thread_id, "detail": self.scrub_diagnostic(msg)[:200]})
                return
            n = usage.get("input_tokens")
            limit = int(len(prompt) * TOKENS_PER_CHAR_ESTIMATE * self.factor) + self.slack
            if not req.images and isinstance(n, int) and n > limit:
                yield Chunk("error", f"codex が利用者の約束事かツールを読んでいる疑い(入力が {n} トークンで、見積もりの上限 {limit} を超えている)。返事は使わずに止めた",
                            codes.USER_CONFIG_LOADED, {"session_id": thread_id, "usage": usage})
                return
            text = messages[-1] if messages else ""
            if not text:
                yield Chunk("error", "codex の返事が空だった", codes.BACKEND_ERROR, {"session_id": thread_id})
                return
            yield Chunk("text", text)
            yield Chunk("done", meta={"model": mi["model"], "usage": usage,
                                      "input_token_check": "skipped_images" if req.images else "checked",
                                      "finish": None, "session_id": thread_id})
