"""Ollama (a local LLM). Streams from /api/chat. `think: false` is required on Ollama 0.40 (`/no_think` does not work)."""

from . import codes
from .http_common import response_lines, response_json, TransportError, configured_opener, MAX_TAGS_BYTES
from contextlib import closing
import base64
import json
import urllib.error
import urllib.request

from .base import TOKENS_PER_CHAR_ESTIMATE, Backend, Chunk, is_loopback, system_with_documents, http_rules_delivered, pick_task_model, validate_task_models, clean_model

import re

DEFAULT_NUM_CTX = 32768
TOO_LONG = re.compile(r"request \((\d+) tokens?\) exceeds the available context size \((\d+) tokens?\)", re.I)


def too_long_error(detail):
    """Ollama's refusal of an input that does not fit (it is sent when `truncate` is false) -> a Chunk, or None."""
    m = TOO_LONG.search(detail or "")
    if not m:
        return None
    return Chunk("error", f"LLM に渡す量が多すぎる({m.group(1)} トークン、上限 {m.group(2)})。材料や添付を減らすか、設定の num_ctx を大きくする。"
                 "黙って古い所を落とすことはしていない", codes.CONTEXT_TOO_LARGE)
RESERVED_TOKENS = 8192          # an estimate: the instruction, the conversation so far and the reply


class OllamaBackend(Backend):
    type = "ollama"
    kind = "local"

    def __init__(self, id, label, cfg, opener=None):
        super().__init__(id, label, cfg)
        self.base_url = cfg.get("base_url", "http://127.0.0.1:11434").rstrip("/")
        self.external = cfg.get("external", not is_loopback(self.base_url))
        validate_task_models(cfg)
        self.model_map = dict(cfg.get("models", {}))
        self.opener = configured_opener(cfg, opener, self.base_url)

    def models(self):
        return {"chat": pick_task_model(self.cfg, "chat"), **self.model_map}

    def context_tokens(self):
        return int(self.cfg.get("num_ctx", DEFAULT_NUM_CTX))

    def pick_model(self, req):
        return self.chosen_model(req)

    def blocked_reason(self, short=False):
        if not pick_task_model(self.cfg, "chat"):
            return "選べない: chat 用のモデルが設定されていない(model / models.chat)"
        return None

    def list_status(self):
        """One tags lookup per mouth, with the existing two-second deadline."""
        try:
            document = response_json(self.opener, urllib.request.Request(self.base_url + "/api/tags"), 2, MAX_TAGS_BYTES)
            names = {m.get("name") for m in document.get("models", []) if isinstance(m, dict)}
            names = {name for name in names if isinstance(name, str) and name}
        except Exception:
            return {"code": codes.UNREACHABLE, "args": {}}, None
        if not names:
            return None, None
        def canonical(name):
            return name[:-7] if name.endswith(":latest") else name
        names = {canonical(name) for name in names}
        configured = [("model", self.cfg.get("model")),
                      *(("models." + task, model) for task, model in self.model_map.items()),
                      *(("model_choices", model) for model in self.cfg.get("model_choices", []))]
        for field, model in configured:
            if model and canonical(model) not in names:
                return None, {"code": codes.MODEL_NOT_LISTED,
                              "args": {"field": field, "model": clean_model(model) or ""}}
        return None, None

    def _checked(self):
        reason = self.blocked_reason()
        if reason:
            return False, reason, reason
        reason, notice = self.list_status()
        if reason:
            return False, "Ollama に接続できません", f"Ollama に接続できない({self.scrub_diagnostic(self.base_url)})"
        note = "相手のモデルの一覧に、この名前が見つかりません。そのまま使える場合もあります。" if notice else ""
        return True, note, note

    @staticmethod
    def _missing_model(detail):
        """True when one line says "model ... not found" (same result as the regular expression
        r"model\\b.*\\bnot found\\b" with re.I, but in time linear in the length of the text)."""
        def word(ch):
            return ch.isalnum() or ch == "_"
        for line in str(detail).lower().split("\n"):
            end = line.find("model")
            while end >= 0 and word(line[end + 5:end + 6]):
                end = line.find("model", end + 1)
            if end < 0:
                continue
            at = line.find("not found", end + 5)
            while at >= 0:
                if not word(line[at - 1:at]) and not word(line[at + 9:at + 10]):
                    return True
                at = line.find("not found", at + 1)
        return False

    def _stream(self, req, cancel, mi):
        unavailable = self.unavailable_chunk()
        if unavailable:
            yield unavailable
            return
        model = self.chosen_model(req)
        if not model:
            yield Chunk("error", "画像を読むモデルが設定されていない", codes.NO_MODEL)
            return
        system = system_with_documents(req, self.rules_placement)
        msgs = [{"role": "system", "content": system}] if system else []
        for i, m in enumerate(req.messages):
            item = {"role": m.role, "content": self.rules_for_message(req, i)}
            if req.images and i == req.last_user_index and m.role == "user":
                item["images"] = [base64.b64encode(im.data).decode("ascii") for im in req.images]
            msgs.append(item)
        # truncate false: an input that does not fit is refused with an error, not cut without a word (measured on Ollama 0.40.18:
        # a 9043 token input sent with num_ctx 4096 was cut to 2050 and answered)
        body = {"model": model, "messages": msgs, "stream": True, "truncate": False,
                "options": {"num_ctx": self.context_tokens()}}
        if req.schema is not None and self.cfg.get("structured", True):      # constrain the answer to the shape (Ollama 0.5 and later)
            body["format"] = req.schema
        if req.temperature is not None:
            body["options"]["temperature"] = req.temperature
        if self.cfg.get("think", False) is not None:
            body["think"] = bool(self.cfg.get("think", False))
        if not http_rules_delivered(req, self.mouth_kind, body, self.rules_placement):
            yield Chunk("error", code=codes.RULES_NOT_DELIVERED)
            return
        try:
            http = urllib.request.Request(self.base_url + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                          headers={"Content-Type": "application/json"}, method="POST")
        except Exception:
            yield Chunk("error", code=codes.UNREACHABLE, meta={"args": {}})
            return
        lines = response_lines(self.opener, http, self.request_timeout(req), cancel,
                               secrets=self._diagnostic_secrets())
        try:
            with closing(lines):
                yield from self._read_lines(lines, req, cancel, mi, model)
        except TransportError as exc:
            if not cancel.is_set():
                chunk = exc.chunk
                if chunk.code == codes.http_error(404) and self._missing_model(chunk.meta.get("detail")):
                    chunk.code = codes.NO_MODEL
                yield too_long_error(chunk.meta.get("detail")) or chunk

    def _read_lines(self, lines, req, cancel, mi, model):
        try:
            for raw in lines:
                if cancel.is_set():
                    return
                line = raw.strip() if isinstance(raw, (bytes, bytearray)) else raw.strip().encode()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    yield Chunk("error", "Ollama の応答が JSON でない", codes.BAD_RESPONSE)
                    return
                if obj.get("error"):
                    yield too_long_error(str(obj["error"])) or Chunk("error", "Ollama がエラーを返した", codes.NO_MODEL if self._missing_model(obj["error"]) else codes.BACKEND_ERROR, {"detail": self.scrub_diagnostic(obj['error'])[:300]})
                    return
                msg = obj.get("message") or {}
                if msg.get("thinking"):
                    yield Chunk("thinking", msg["thinking"])
                if msg.get("content"):
                    yield Chunk("text", msg["content"])
                if obj.get("done"):
                    mi.update(self.safe_model_info(obj["model"], "reported") if obj.get("model") else self.safe_model_info(model))
                    yield Chunk("done", meta={"model": obj.get("model", model), "finish": obj.get("done_reason"),
                                              "usage": {k: obj[k] for k in ("prompt_eval_count", "eval_count", "total_duration") if k in obj}})
                    return
            if not cancel.is_set():
                yield Chunk("error", "Ollama の応答が途中で切れた", codes.TRUNCATED)
        except TransportError:
            raise
        except Exception as exc:
            if not cancel.is_set():
                yield Chunk("error", "Ollama の読み取りに失敗", codes.READ_FAILED,
                            {"detail": self.scrub_diagnostic(str(exc))[:200]})
