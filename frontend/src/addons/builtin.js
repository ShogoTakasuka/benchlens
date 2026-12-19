/**
 * Built-in addons.
 *
 * Registers the features that ship with the app. They are ordinary addons —
 * the same mechanism third-party features use — which keeps the registry
 * honest (the app dogfoods its own addon API).
 *
 * Import this module once (side effect) before reading getAddons().
 */

import { registerAddon } from './registry';
import ImageQA from '../components/ImageQA';
import ImageOCR from '../components/ImageOCR';
import ImageCompare from '../components/ImageCompare';
import ThemeAddon from '../components/ThemeAddon';

// Workspace addons: feature panels shown inside the Uploader.
registerAddon({
    id: 'ai-qa',
    requiresLLM: true,
    label: { en: 'Ask AI about Images', ja: '画像についてAIに質問' },
    Component: ImageQA
});

registerAddon({
    id: 'ocr',
    requiresLLM: true,
    label: { en: 'OCR Note to Experiment', ja: 'ノートOCRを実験に取込' },
    Component: ImageOCR
});

registerAddon({
    id: 'compare',
    requiresLLM: true,
    label: { en: 'Compare / Classify / Critique', ja: '比較・分類・批評' },
    Component: ImageCompare
});

// Global addon: app-wide settings, rendered on the Addons page.
registerAddon({
    id: 'appearance',
    scope: 'global',
    label: { en: 'Appearance (theme & fonts)', ja: '外観（テーマ・フォント）' },
    Component: ThemeAddon
});
