"""OpenAI-compatible chat completions SSE mouth."""
import base64
import json

from . import codes
from .base import Chunk, is_loopback, system_with_documents
from .http_common import APIBackend


class OpenAIBackend(APIBackend):
    type = 'openai-api'
    default_url = ''
    default_key_env = ''

    def __init__(self, id, label, cfg, opener=None):
        super().__init__(id, label, cfg, opener)
        self.external = cfg.get("external", not is_loopback(self.base_url))

    def prepare(self, req, key):
        system = system_with_documents(req, self.rules_placement)
        messages = [{'role': 'system', 'content': system}] if system else []
        for i, message in enumerate(req.messages):
            content = self.rules_for_message(req, i)
            if req.images and i == req.last_user_index and message.role == 'user':
                content = [{'type': 'text', 'text': self.rules_for_message(req, i)}] + [
                    {'type': 'image_url', 'image_url': {'url': 'data:' + im.mime + ';base64,' + base64.b64encode(im.data).decode('ascii')}}
                    for im in req.images]
            messages.append({'role': message.role, 'content': content})
        body = {'model': self.chosen_model(req), 'messages': messages, 'stream': True,
                'stream_options': {'include_usage': True}}
        if req.schema is not None and self.cfg.get('structured', True):
            body['response_format'] = {'type': 'json_schema', 'json_schema': {
                'name': 'answer', 'schema': req.schema, 'strict': False}}
        if req.temperature is not None:
            body['temperature'] = req.temperature
        url = self.base_url + '/chat/completions'
        return url, body, ({'Authorization': 'Bearer ' + key} if self.key_env else {})

    def parse(self, payloads, req, mi, key):
        usage, finish = {}, None
        for payload in payloads:
            if payload == '[DONE]':
                if finish is not None:
                    yield Chunk('done', meta={'usage': usage, 'finish_reason': finish})
                else:
                    yield Chunk('error', code=codes.TRUNCATED, meta={'args': {}})
                return
            if not payload:
                continue
            obj = json.loads(payload)
            if obj.get('model'):
                mi.update(self.safe_model_info(obj['model'], 'reported'))
            if obj.get('error'):
                yield self.provider_error(obj['error'], key)
                return
            if obj.get('usage'):
                usage = obj['usage']
            for choice in obj.get('choices', []):
                reason = choice.get('finish_reason')
                if reason == 'content_filter' or choice.get('delta', {}).get('refusal'):
                    yield Chunk('error', code=codes.BLOCKED, meta={'args': {}})
                    return
                if reason is not None:
                    if reason not in ('stop', 'length', 'tool_calls', 'function_call'):
                        yield Chunk('error', code=codes.BACKEND_ERROR, meta={'args': {}})
                        return
                    finish = reason
                text = choice.get('delta', {}).get('content')
                if text:
                    yield Chunk('text', text)
        yield Chunk('error', code=codes.TRUNCATED, meta={'args': {}})
