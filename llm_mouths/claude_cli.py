"""`claude -p` as a child process (no shell, arguments as a list, time limit).

The conversation and the attachments go in through standard input. The instruction text (`system`: the application's rules
and the instruction of the round) goes with `--system-prompt`, as in the source, so it must never hold a user's input, an
LLM's output or text taken out of a document. Text is passed on as it arrives; if a tool use turns up later the stream ends with
an error (code tool_attempted) and the text so far must not be used as the reply. Tools are turned off, settings are not loaded (only a deny rule for Read is given, against "@path"), and the
child runs in an empty temporary directory so that it cannot read the project. Images use base64 stream-json input.
"""

from . import codes
import base64
import json
import os

from .base import Backend, Chunk
from .cli_common import Child, _command_limits, conversation_text, classify_failure


# Claude Code replaces "@/absolute/path" in the prompt by the file's content before the model answers. That is not a tool
# call, so `--tools ""` does not stop it, and the file would be read with the application's own rights. A deny rule for
# Read given with --settings stops it (measured with Claude Code 2.1.347 together with `--setting-sources ""`; the text of the
# user is not changed).
FILE_READ_SETTINGS = json.dumps({"permissions": {"deny": ["Read"]}}, separators=(",", ":"))

LOGIN_HINTS = ("invalid api key", "please run /login", "oauth", "authentication", "401", "not logged in", "login")


def init_leaks(obj, cwd, allow_tools=()):
    """What in the `system/init` line shows that the user's own configuration was loaded (empty list = nothing seen).

    This is what the README's check looks at too: no tools, no MCP servers, no skills / slash commands, only built-in
    plugins, and the auto-memory folder belongs to the empty temporary directory (not to the user's projects)."""
    leaks = []
    tools = [t for t in obj.get("tools") or [] if t not in allow_tools]
    if tools:
        leaks.append(f"ツールが有効({len(tools)} 個)")
    if obj.get("mcp_servers"):
        leaks.append(f"MCP サーバーが有効({len(obj['mcp_servers'])} 個)")
    if obj.get("skills") or obj.get("slash_commands"):
        leaks.append("スキル・スラッシュコマンドが有効")
    if any(str(p.get("source", "")).split("@")[-1] != "builtin" for p in obj.get("plugins") or [] if isinstance(p, dict)):
        leaks.append("組み込みでないプラグインが有効")
    auto = ((obj.get("memory_paths") or {}).get("auto")) or ""
    key = "".join(ch if ch.isalnum() else "-" for ch in os.path.basename(cwd))
    if auto and key not in auto:
        leaks.append("自動メモリーの置き場が空の一時フォルダのものではない")
    if os.path.realpath(obj.get("cwd", cwd)) != os.path.realpath(cwd):
        leaks.append("作業フォルダが空の一時フォルダではない")
    return leaks


class ClaudeCliBackend(Backend):
    type = "claude"
    external = True
    transport = "command"
    kind = "command"

    def __init__(self, id, label, cfg):
        super().__init__(id, label, cfg)
        self.model = cfg.get("model")
        self.timeout = float(cfg.get("timeout", 1800))

    def login_location(self):
        return "per_user"

    def models(self):
        return {task: model or "(claude の既定)" for task, model in super().models().items()}

    def blocked_reason(self, short=False):
        return self.executable_reason(short)

    def _checked(self):
        reason, short = self.blocked_reason(), self.blocked_reason(short=True)
        return (False, short, reason) if reason else (True, "ログインが切れていると呼んだ時に分かる", "ログインが切れていると呼んだ時に分かる")

    def _stream(self, req, cancel, mi):
        unavailable = self.unavailable_chunk()
        if unavailable:
            yield unavailable
            return
        cmd = [self.exe, "-p", "--output-format", "stream-json", "--include-partial-messages", "--verbose",
               "--tools", "", "--disable-slash-commands", "--no-session-persistence", "--setting-sources", "",
               "--settings", FILE_READ_SETTINGS, "--strict-mcp-config", "--system-prompt", req.system]
        model = self.chosen_model(req)
        if model:
            cmd += ["--model", model]
        use_schema = bool(req.schema is not None and self.cfg.get("structured", False))
        if use_schema:
            cmd += ["--json-schema", json.dumps(req.schema, ensure_ascii=False)]
        stdin = conversation_text(req)
        if req.images:
            cmd += ["--input-format", "stream-json"]
            content = [{"type": "image", "source": {"type": "base64", "media_type": im.mime,
                        "data": base64.b64encode(im.data).decode("ascii")}} for im in req.images]
            content.append({"type": "text", "text": stdin})
            stdin = json.dumps({"type": "user", "message": {"role": "user", "content": content},
                                "parent_tool_use_id": None, "session_id": ""}, ensure_ascii=False) + "\n"
        if not cmd[cmd.index("--system-prompt") + 1].startswith(req.rules_prefix):
            yield Chunk("error", code=codes.RULES_NOT_DELIVERED)
            return
        with Child(cmd, stdin, timeout=self.request_timeout(req), env=self._login_env, cancel=cancel, name="claude",
                   limits=_command_limits(self.cfg)) as ch:
            if ch.error:
                yield ch.error
                return
            model, result, final_text, pending, session_id = None, None, [], [], ""
            init_seen, emitted = False, False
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
                session_id = obj.get("session_id") or session_id
                if t == "system" and obj.get("subtype") == "init":
                    init_seen = True
                    model = obj.get("model", model)
                    if model:
                        mi.update(self.safe_model_info(model, "reported"))
                    leaks = init_leaks(obj, ch.cwd, ('StructuredOutput',) if use_schema else ())
                    if leaks:
                        ch.kill()
                        yield Chunk("error", "claude -p が利用者の設定を読んでいる疑い(" + "、".join(leaks) + ")。止めた",
                                    codes.USER_CONFIG_LOADED, {"session_id": session_id})
                        return
                    for early in pending:          # anything that arrived before the init line is shown only after init is checked
                        emitted = emitted or early.kind == "text"
                        yield early
                    pending.clear()
                elif t == "stream_event":
                    event = obj.get("event") or {}
                    block = event.get("content_block") or {}
                    if block.get("type") in ("tool_use", "server_tool_use") and not (use_schema and block.get("name") == "StructuredOutput"):
                        ch.kill()
                        yield Chunk("error", "claude が道具を使った疑い。返事は使わずに止めた", codes.TOOL_ATTEMPTED, {"session_id": session_id})
                        return
                    d = event.get("delta") or {}
                    if d.get("type") == "text_delta" and d.get("text"):
                        if init_seen:
                            emitted = True
                            yield Chunk("text", d["text"])    # shown in order; a later tool use ends the stream with an error
                        else:
                            pending.append(Chunk("text", d["text"]))
                    elif d.get("type") == "thinking_delta" and d.get("thinking"):
                        if init_seen:
                            yield Chunk("thinking", d["thinking"])
                        else:
                            pending.append(Chunk("thinking", d["thinking"]))
                elif t == "assistant":
                    for c in (obj.get("message") or {}).get("content", []):
                        if c.get("type") in ("tool_use", "server_tool_use") and not (use_schema and c.get("name") == "StructuredOutput"):
                            ch.kill()
                            yield Chunk("error", "claude が道具を使った疑い。返事は使わずに止めた", codes.TOOL_ATTEMPTED, {"session_id": session_id})
                            return
                        if c.get("type") == "text":
                            final_text.append(c.get("text", ""))
                elif t == "result":
                    result = obj
                    mu = result.get("modelUsage") or {}
                    if not model and mu:
                        mi.update(self.safe_model_info(next(iter(mu)), "reported"))
                    break
            code, err = ch.finish(completed=result is not None)
            if cancel.is_set():
                return
            meta = {"session_id": session_id}
            if ch.error:
                yield ch.error
                return
            if ch.timed_out:
                yield Chunk("error", f"claude が {self.request_timeout(req):g} 秒で終わらなかった", codes.TIMEOUT, meta)
                return
            if result is None or result.get("is_error") or code != 0:
                msg = (result or {}).get("result") or err.strip() or f"終了コード {code}"
                kind = classify_failure(str(msg) + err, code)
                text = {codes.LOGIN_EXPIRED: "claude のログインが切れている。ログインをやり直す",
                        codes.QUOTA_EXCEEDED: "claude の使用量の上限に達した"}.get(kind, "claude -p が失敗した")
                yield Chunk("error", text, kind, {**meta, "detail": self.scrub_diagnostic(msg)[:300]})
                return
            if not init_seen:
                yield Chunk("error", "claude の出力に init の行が無い。返事は使わずに止めた", codes.USER_CONFIG_LOADED, meta)
                return
            if not emitted:
                so = result.get("structured_output")
                text = json.dumps(so, ensure_ascii=False) if (use_schema and "structured_output" in result) else ""
                text = text or (result.get("result") or "") or "".join(final_text)
                if text:
                    yield Chunk("text", text)
            yield Chunk("done", meta={**meta, "model": mi["model"], "usage": result.get("usage", {}),
                                      "finish": result.get("stop_reason"), "cost_usd": result.get("total_cost_usd")})
