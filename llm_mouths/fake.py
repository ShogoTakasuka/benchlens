"""A fake LLM with fixed behaviour, for tests and for trying the screen without any model."""

from . import codes
import time

from .base import Backend, Chunk, model_info


class FakeBackend(Backend):
    type = "fake"
    kind = "local"
    external = False
    transport = "fake"

    def __init__(self, id, label, cfg):
        super().__init__(id, label, cfg)
        self.external = bool(cfg.get("external", False))
        self.delay = float(cfg.get("delay", 0.0))

    def models(self):
        return {"chat": "fake-1"}

    def call_model(self, req):
        return model_info("fake-1")

    def _stream(self, req, cancel, mi):
        mi.update(model="fake-1", model_source="reported")
        last = req.messages[-1].text if req.messages else ""
        if "[[error]]" in last:
            yield Chunk("error", "偽の LLM のエラー", codes.FAKE_ERROR)
            return
        for _ in range(int(last.count("[[wait]]") and 20)):
            if cancel.is_set():
                return
            time.sleep(0.05)
            yield Chunk("thinking", ".")
        body = (f"偽の返事です。task={req.task}、会話 {len(req.messages)} 件、添付 {len(req.documents)} 件、画像 {len(req.images)} 枚。\n"
                f"| 項目 | 値 |\n|---|---|\n| 最後の発言 | {last[:40]} |\n")
        for i in range(0, len(body), 8):
            if cancel.is_set():
                return
            if self.delay:
                time.sleep(self.delay)
            yield Chunk("text", body[i:i + 8])
        yield Chunk("done", meta={"model": "fake-1", "usage": {}})
