"""Anthropic Messages SSE mouth."""
import base64
import json

from . import codes
from .base import Chunk, system_with_documents
from .http_common import APIBackend

ANTHROPIC_VERSION = '2023-06-01'
DEFAULT_MAX_TOKENS = 4096


class AnthropicBackend(APIBackend):
    type = 'anthropic-api'
    default_url = 'https://api.anthropic.com'
    default_key_env = ''

    def prepare(self, req, key):
        messages = []
        for i, message in enumerate(req.messages):
            content = [{'type': 'text', 'text': self.rules_for_message(req, i)}]
            if req.images and i == req.last_user_index and message.role == 'user':
                content += [{'type': 'image', 'source': {'type': 'base64', 'media_type': im.mime,
                             'data': base64.b64encode(im.data).decode('ascii')}} for im in req.images]
            messages.append({'role': message.role, 'content': content})
        body = {'model': self.chosen_model(req),
                'messages': messages, 'stream': True, 'max_tokens': DEFAULT_MAX_TOKENS}
        system = system_with_documents(req, self.rules_placement)
        if system:
            body['system'] = system
        if req.temperature is not None:
            body['temperature'] = req.temperature
        return self.base_url + '/v1/messages', body, {'x-api-key': key, 'anthropic-version': ANTHROPIC_VERSION}

    def parse(self, payloads, req, mi, key):
        usage, finish = {}, None
        started = False
        for payload in payloads:
            if not payload:
                continue
            obj = json.loads(payload)
            event = obj.get('type')
            if event == 'error':
                yield self.provider_error(obj.get('error', {}), key)
                return
            if event == 'message_start':
                message = obj['message']
                started = True
                if message.get('model'):
                    mi.update(self.safe_model_info(message['model'], 'reported'))
                usage.update(message.get('usage', {}))
            elif event == 'content_block_delta':
                delta = obj.get('delta', {})
                if delta.get('type') == 'text_delta' and delta.get('text'):
                    yield Chunk('text', delta['text'])
            elif event == 'message_delta':
                reason = obj.get('delta', {}).get('stop_reason')
                if reason == 'refusal':
                    yield Chunk('error', code=codes.BLOCKED, meta={'args': {}})
                    return
                if reason is not None:
                    if reason not in ('end_turn', 'max_tokens', 'stop_sequence', 'tool_use', 'pause_turn'):
                        yield Chunk('error', code=codes.BACKEND_ERROR, meta={'args': {}})
                        return
                    finish = reason
                usage.update(obj.get('usage', {}))
            elif event == 'message_stop':
                if started and finish is not None:
                    yield Chunk('done', meta={'usage': usage, 'stop_reason': finish})
                else:
                    yield Chunk('error', code=codes.TRUNCATED, meta={'args': {}})
                return
        yield Chunk('error', code=codes.TRUNCATED, meta={'args': {}})
