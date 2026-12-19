import { llmOptionReason } from '../constants/llmMessages.js';
import { choiceReason } from './llmLoginReason.js';

export function modelChoiceState(row, modelsSelected) {
    const models = row?.models ?? [];
    const saved = row && modelsSelected && Object.prototype.hasOwnProperty.call(modelsSelected, row.id)
        ? modelsSelected[row.id] : null;
    const stale = saved !== null && !models.includes(saved);
    const show = models.length > 1;
    return {
        models,
        show,
        stale,
        reset: stale && !show,
        value: stale ? '' : saved ?? row?.default_model ?? '',
    };
}

export function optionLabel(row, lang, loginState) {
    if (!row.available) {
        return row.label + ' — ' + llmOptionReason(choiceReason(row.reason, loginState), lang);
    }
    return row.model && !modelChoiceState(row).show ? row.label + '(' + row.model + ')' : row.label;
}
