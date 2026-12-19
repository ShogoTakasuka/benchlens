import assert from 'node:assert/strict';
import { test } from 'node:test';
import { llmModelChoiceMessage, llmResetModelLabel, llmWorkError } from '../frontend/src/constants/llmMessages.js';
import { addonMessage } from '../frontend/src/utils/llmLoginReason.js';
import { modelChoiceState, optionLabel } from '../frontend/src/utils/llmModelChoice.js';

const chatgpt = { id: 'chatgpt', models: ['default-chatgpt', 'other-chatgpt'], default_model: 'default-chatgpt' };
const claude = { id: 'claude', models: ['default-claude', 'other-claude'], default_model: 'default-claude' };

test('shows the model picker only with two or more configured choices', () => {
    assert.equal(modelChoiceState(undefined, {}).show, false);
    assert.equal(modelChoiceState({ models: [] }, {}).show, false);
    assert.equal(modelChoiceState({ models: ['one'], default_model: 'one' }, {}).show, false);
    assert.equal(modelChoiceState(chatgpt, {}).show, true);
    assert.equal(modelChoiceState(chatgpt, {}).value, 'default-chatgpt');
    assert.deepEqual(modelChoiceState(chatgpt, {}).models, chatgpt.models);
});

test('restores the saved model for the current LLM only', () => {
    const saved = { chatgpt: 'other-chatgpt', claude: 'other-claude' };
    assert.equal(modelChoiceState(chatgpt, saved).value, 'other-chatgpt');
    assert.equal(modelChoiceState(claude, saved).value, 'other-claude');
    assert.equal(modelChoiceState(chatgpt, saved).value, 'other-chatgpt');
    assert.equal(modelChoiceState(claude, { chatgpt: saved.chatgpt }).value, 'default-claude');
});

test('keeps a removed selection unresolved even if the picker is hidden', () => {
    for (const models of [chatgpt.models, ['default-chatgpt'], []]) {
        const state = modelChoiceState({ ...chatgpt, models }, { chatgpt: 'removed-model' });
        assert.equal(state.stale, true);
        assert.equal(state.reset, models.length <= 1);
        assert.equal(state.value, '');
    }
});

test('gives model selection errors in Japanese and English on both screens', () => {
    const error = { status: 400, code: 'model_not_allowed', args: {} };
    assert.equal(addonMessage(error.code, 'ja'), '選んだモデルは今は使えません。モデルを選び直してください。');
    assert.equal(addonMessage(error.code, 'en'), 'The selected model is not available now. Choose another model.');
    assert.equal(llmModelChoiceMessage('ja', false), '選んだモデルは今は使えません。モデルを選び直してください。');
    assert.equal(llmModelChoiceMessage('en', false), 'The selected model is not available now. Choose another model.');
    assert.equal(llmWorkError(error, 'ja'), '選んだモデルは今は使えません。アドオンのページで選び直してください。');
    assert.equal(llmWorkError(error, 'en'), 'The selected model is not available now. Choose another on the Addons page.');
});

test('labels LLM options according to model picker visibility and availability', () => {
    const row = { label: 'Ollama', model: 'gemma3:12b', available: true };
    for (const models of [[], ['gemma3:12b'], ['gemma3:12b', 'another-model']]) {
        assert.equal(optionLabel({ ...row, models }, 'en'), models.length > 1 ? 'Ollama' : 'Ollama(gemma3:12b)');
        assert.equal(optionLabel({ ...row, models, available: false, reason: { code: 'unreachable' } }, 'en'),
            'Ollama — Cannot connect');
    }
    assert.equal(optionLabel({ ...row, model: null, models: [] }, 'en'), 'Ollama');
});

test('gives reset instructions with the button label when the model picker is hidden', () => {
    for (const models of [[], ['default-chatgpt']]) {
        const state = modelChoiceState({ ...chatgpt, models }, { chatgpt: 'removed-model' });
        const error = { code: 'model_not_allowed', status: 400, args: { reset_model: state.reset } };
        const ja = llmResetModelLabel('ja');
        const en = llmResetModelLabel('en');
        assert.equal(ja, '既定のモデルに戻す');
        assert.equal(en, 'Use the default model');
        assert.equal(llmModelChoiceMessage('ja', state.reset), `選んだモデルは今は使えません。「${ja}」を押してください。`);
        assert.equal(llmModelChoiceMessage('en', state.reset), `The selected model is not available now. Press “${en}”.`);
        assert.equal(llmWorkError(error, 'ja'), `選んだモデルは今は使えません。アドオンのページで「${ja}」を押してください。`);
        assert.equal(llmWorkError(error, 'en'), `The selected model is not available now. Press “${en}” on the Addons page.`);
    }
});
