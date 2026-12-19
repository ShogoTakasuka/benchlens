"""Gemini REST SSE mouth; tested only with fake API responses."""
import base64
import json
from urllib.parse import quote

from . import codes
from .base import Chunk, system_with_documents
from .http_common import APIBackend

# Only these provider words may appear in refusal arguments.
REFUSALS = frozenset({'SAFETY', 'PROHIBITED_CONTENT', 'BLOCKLIST', 'SPII',
                      'RECITATION', 'IMAGE_SAFETY', 'IMAGE_PROHIBITED_CONTENT'})
BLOCK_REASONS = REFUSALS | {'OTHER', 'BLOCK_REASON_UNSPECIFIED'}


class GeminiBackend(APIBackend):
    type = 'gemini-api'
    default_url = 'https://generativelanguage.googleapis.com'
    default_key_env = 'GEMINI_API_KEY'

    def prepare(self, req, key):
        contents = []
        for i, message in enumerate(req.messages):
            parts = [{'text': self.rules_for_message(req, i)}]
            if req.images and i == req.last_user_index and message.role == 'user':
                parts += [{'inlineData': {'mimeType': im.mime, 'data': base64.b64encode(im.data).decode('ascii')}}
                          for im in req.images]
            contents.append({'role': 'user' if message.role == 'user' else 'model', 'parts': parts})
        body = {'contents': contents}
        system = system_with_documents(req, self.rules_placement)
        if system:
            body['systemInstruction'] = {'parts': [{'text': system}]}
        if req.schema is not None and self.cfg.get('structured', True):
            body['generationConfig'] = {'responseMimeType': 'application/json', 'responseJsonSchema': req.schema}
        if req.temperature is not None:
            body.setdefault('generationConfig', {})['temperature'] = req.temperature
        model = quote(self.chosen_model(req), safe='')
        return (f'{self.base_url}/v1beta/models/{model}:streamGenerateContent?alt=sse', body,
                {'x-goog-api-key': key})

    def parse(self, payloads, req, mi, key):
        usage = {}
        for payload in payloads:
            if not payload or payload == '[DONE]':
                continue
            obj = json.loads(payload)
            if obj.get('modelVersion'):
                mi.update(self.safe_model_info(obj['modelVersion'], 'reported'))
            if obj.get('error'):
                yield self.provider_error(obj['error'], key)
                return
            block = obj.get('promptFeedback', {}).get('blockReason')
            if block:
                yield Chunk('error', code=codes.BLOCKED, meta={'args': {'reason': block} if block in BLOCK_REASONS else {}})
                return
            candidates = obj.get('candidates')
            if candidates == []:
                yield Chunk('error', code=codes.BLOCKED, meta={'args': {}})
                return
            usage = obj.get('usageMetadata', usage)
            for candidate in candidates or []:
                finish = candidate.get('finishReason')
                if finish in REFUSALS:
                    yield Chunk('error', code=codes.BLOCKED, meta={'args': {'reason': finish}})
                    return
                if finish and finish not in ('STOP', 'MAX_TOKENS'):
                    yield Chunk('error', code=codes.BACKEND_ERROR, meta={'args': {}})
                    return
                for part in candidate.get('content', {}).get('parts', []):
                    if part.get('text'):
                        yield Chunk('thinking' if part.get('thought') else 'text', part['text'])
                if finish:
                    yield Chunk('done', meta={'usage': usage, 'finish': finish})
                    return
        yield Chunk('error', code=codes.TRUNCATED, meta={'args': {}})
