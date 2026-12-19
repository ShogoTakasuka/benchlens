import assert from 'node:assert/strict';
import { formatLlmTag, nextAiMeta } from '../frontend/src/utils/llmTag.js';

const generated = { label: 'Ollama', model: 'gemma3' };

const edited = nextAiMeta(generated, 'Edited AI caption');
assert.equal(edited, generated);
assert.equal(formatLlmTag(edited), ' · Ollama (gemma3)');

for (const emptyText of ['', ' \t\n ']) {
    const cleared = nextAiMeta(generated, emptyText);
    assert.equal(cleared, undefined);
    const rewritten = nextAiMeta(cleared, 'Handwritten caption');
    assert.equal(formatLlmTag(rewritten), '');
}

assert.equal(formatLlmTag(nextAiMeta(undefined, 'Handwritten from the start')), '');

// A mouth that cannot name its model (a chatgpt mouth without "model") marks the note with the label only,
// never with empty parentheses.
assert.equal(formatLlmTag({ label: 'ChatGPT', model: null, model_source: 'unknown' }), ' · ChatGPT');
assert.equal(formatLlmTag({ label: 'ChatGPT', model: '', model_source: 'unknown' }), ' · ChatGPT');
assert.equal(formatLlmTag({ label: 'ChatGPT', model: undefined }), ' · ChatGPT');

assert.equal('🤖 Ask AI about Images' + formatLlmTag({
    label: 'ChatGPT', model: 'gpt-6.2-sol', model_source: 'requested'
}), '🤖 Ask AI about Images · ChatGPT (gpt-6.2-sol)');
assert.equal(formatLlmTag({
    label: 'Claude', model: 'reported-model', model_source: 'reported'
}), ' · Claude (reported-model)');
