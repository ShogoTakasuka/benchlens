/**
 * Uploader Module
 * 
 * Provides image upload functionality for BenchLens (a mobile front end for eLabFTW).
 * Allows users to select, preview, crop, and upload images to experiments.
 * 
 * Features:
 * - Multiple image selection
 * - Image preview with thumbnails
 * - Image cropping/editing before upload
 * - Automatic image resizing
 * - Table cell dimension adjustment for inserted images
 * 
 * @module Uploader
 */

import React, { useState, useEffect, useMemo, useRef } from 'react';
import { llmStatusMessage, llmWorkError } from '../constants/llmMessages';
import { codedErrorMessage } from '../constants/apiMessages';
import { prepareAIImages } from '../utils/llmImages';
import { formatLlmTag, nextAiMeta } from '../utils/llmTag';
import ImageCropper from './ImageCropper';
import BodyPlacer from './BodyPlacer';
import { useLang } from '../constants/lang';
import { getAddons } from '../addons/registry';
import { isAddonEnabled } from '../addons/prefs';
import { rewriteBodyForLazyImages, installLazyImages, TRANSPARENT_GIF } from '../utils/lazyImages';
import { sanitizeNoteHtml, NOTE_CONTAINER_STYLE } from '../utils/sanitizeNote';
import { patchBodyIfUnchanged } from '../utils/bodyGuard';

/**
 * Return the note HTML with every <details> (TinyMCE accordion) CLOSED, so
 * the read-only note view starts folded like eLabFTW itself; the native
 * <summary> opens a section on tap. Display only; the saved body is never
 * modified by this. Images inside a closed section are not visible, so the
 * lazy loader does not fetch them until the section is opened.
 */
export function collapseAccordions(html) {
    if (!html) return html;
    try {
        var doc = new DOMParser().parseFromString(html, 'text/html');
        var list = doc.body.querySelectorAll('details');
        for (var i = 0; i < list.length; i++) list[i].removeAttribute('open');
        return doc.body.innerHTML;
    } catch (e) {
        return html;
    }
}
import '../addons/builtin';

var STRINGS = {
    en: {
        loadError: 'Load Error',
        detailsLoadError: 'Could not load the note and its attachments. Reload before editing the note.',
        reloadDetails: 'Reload',
        bodyCheckError: 'Could not read the latest note content. Please try saving again.',
        bodyChanged: 'The note content changed elsewhere. Reload it, then save again.',
        placeholdersSaveFailed: 'Failed to save placeholders: ',
        loading: 'Loading...',
        back: '← Back to List',
        addImagesTo: function (title) { return 'Add Images to: ' + title; },
        selectImages: '📁 Select Images',
        takePhoto: '📷 Take Photo',
        selectedCount: function (n) { return 'Selected: ' + n + ' image(s)'; },
        clearAll: 'Clear All',
        sizeSettings: '📐 Image Size Settings',
        keepRatio: 'Keep aspect ratio',
        height: 'Height:',
        width: 'Width:',
        resizeInfoAuto: function (h) { return 'Displayed in the note at ' + h + 'px height (width auto); the uploaded file is not resized'; },
        resizeInfoWH: function (w, h) { return 'Displayed in the note at ' + w + 'px × ' + h + 'px; the uploaded file is not resized'; },
        commentPlaceholder: 'Comment (optional)',
        aiShort: '🤖 Short',
        aiLong: '🤖 Long',
        aiShortTitle: 'AI: short comment (1-2 sentences)',
        aiLongTitle: 'AI: long comment',
        orderTitle: 'Order',
        moveEarlier: 'Move earlier',
        moveLater: 'Move later',
        remove: 'Remove',
        cropEdit: 'Crop/Edit',
        edit: 'EDIT',
        successMsg: 'Success! Images added.',
        errorPrefix: 'Error: ',
        uploadingN: function (n) { return 'Uploading ' + n + ' images...'; },
        uploadInsert: 'Upload & Insert',
        showNote: 'Show Note Content',
        hideNote: 'Hide Note Content',
        showAttachments: function (n) { return 'Show Attachments (' + n + ')'; },
        hideAttachments: 'Hide Attachments',
        placeSlots: 'Place Images & Text',
        closePlacement: 'Close Placement',
        askAI: 'Ask AI about Images',
        closeQA: 'Close AI Q&A',
        ocrNote: 'OCR Note to Experiment',
        closeOCR: 'Close OCR',
        noteContentTitle: 'Note Content',
        noContent: 'No content',
        imagePlacementTitle: 'Image & Text Placement',
        attachedImages: function (n) { return 'Attached Images (' + n + ')'; },
        noImagesAttached: 'No images attached'
    },
    ja: {
        loadError: '読み込みエラー',
        detailsLoadError: '本文と添付ファイルを読み込めませんでした。読み直してから本文を編集してください。',
        reloadDetails: '読み直す',
        bodyCheckError: '最新の本文を読み込めませんでした。もう一度保存してください。',
        bodyChanged: '本文がほかで変わりました。読み直してから、もう一度保存してください。',
        placeholdersSaveFailed: 'プレースホルダーを保存できませんでした: ',
        loading: '読み込み中...',
        back: '← 一覧に戻る',
        addImagesTo: function (title) { return '画像を追加: ' + title; },
        selectImages: '📁 画像を選択',
        takePhoto: '📷 写真を撮る',
        selectedCount: function (n) { return '選択中: ' + n + '枚'; },
        clearAll: 'すべてクリア',
        sizeSettings: '📐 画像サイズ設定',
        keepRatio: '縦横比を保持',
        height: '高さ:',
        width: '幅:',
        resizeInfoAuto: function (h) { return '本文中の表示サイズ: 高さ ' + h + 'px（幅は自動）。添付ファイル自体は縮小しません'; },
        resizeInfoWH: function (w, h) { return '本文中の表示サイズ: ' + w + 'px × ' + h + 'px。添付ファイル自体は縮小しません'; },
        commentPlaceholder: 'コメント（任意）',
        aiShort: '🤖 短文',
        aiLong: '🤖 長文',
        aiShortTitle: 'AI: 短いコメント（1〜2文）',
        aiLongTitle: 'AI: 長いコメント',
        orderTitle: '順番',
        moveEarlier: '前へ移動',
        moveLater: '後へ移動',
        remove: '削除',
        cropEdit: 'トリミング/編集',
        edit: '編集',
        successMsg: '成功: 画像を追加しました。',
        errorPrefix: 'エラー: ',
        uploadingN: function (n) { return n + '枚をアップロード中...'; },
        uploadInsert: 'アップロードして挿入',
        showNote: '本文を表示',
        hideNote: '本文を隠す',
        showAttachments: function (n) { return '添付を表示 (' + n + ')'; },
        hideAttachments: '添付を隠す',
        placeSlots: '画像・テキストを配置',
        closePlacement: '配置を閉じる',
        askAI: '画像についてAIに質問',
        closeQA: 'AI Q&Aを閉じる',
        ocrNote: 'ノートOCRを実験に取込',
        closeOCR: 'OCRを閉じる',
        noteContentTitle: '本文',
        noContent: '本文なし',
        imagePlacementTitle: '画像・テキストの配置',
        attachedImages: function (n) { return '添付画像 (' + n + ')'; },
        noImagesAttached: '添付画像はありません'
    }
};

/** Escape text for safe insertion into the eLabFTW HTML body. */
function escapeHtml(s) {
    return String(s == null ? '' : s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

/**
 * AuthImage - image of an existing upload, fetched lazily when it scrolls
 * into view (the page-level observer in Uploader loads every
 * img[data-lazy-upload]; see utils/lazyImages.js).
 *
 * @param {number} props.uploadId - ID of the uploaded file
 * @param {string} [props.alt] - Alt text for the image
 * @param {Object} [props.style] - CSS styles to apply to the image
 */
function AuthImage(props) {
    return React.createElement('img', {
        src: TRANSPARENT_GIF,
        'data-lazy-upload': props.uploadId,
        alt: props.alt,
        style: props.style
    });
}



function Uploader(props) {
    var api = props.api;
    var experiment = props.experiment;

    // One IntersectionObserver for the whole page: note view, placer preview,
    // attachment grid and addon thumbnails all render <img data-lazy-upload>
    // and get their bytes only when visible.
    var rootRef = useRef(null);
    useEffect(function () {
        return installLazyImages(rootRef.current, api, experiment.id);
    }, [api, experiment.id]);
    var onBack = props.onBack;
    var lang = useLang();
    var t = STRINGS[lang] || STRINGS.en;

    var filesState = useState([]);
    var files = filesState[0];
    var setFiles = filesState[1];

    var previewsState = useState([]);
    var previews = previewsState[0];
    var setPreviews = previewsState[1];

    // Per-image comment (caption) attached on upload, parallel to `files`.
    var commentsState = useState([]);
    var comments = commentsState[0];
    var setComments = commentsState[1];
    var [aiMeta, setAiMeta] = useState([]);
    var [aiErrors, setAiErrors] = useState([]);
    var generation = useRef(null);

    // Index currently being auto-generated by the LLM (null = none).
    var genIndexState = useState(null);
    var genIndex = genIndexState[0];
    var setGenIndex = genIndexState[1];

    // Whether the vision LLM is available (gates the AI-generate buttons).
    var llmEnabledState = useState(false);
    var llmEnabled = llmEnabledState[0];
    var setLlmEnabled = llmEnabledState[1];
    var llmNoticeState = useState(null);
    var llmNotice = llmNoticeState[0];
    var setLlmNotice = llmNoticeState[1];

    var uploadingState = useState(false);
    var uploading = uploadingState[0];
    var setUploading = uploadingState[1];

    var statusState = useState(null);
    var status = statusState[0];
    var setStatus = statusState[1];

    var errorMsgState = useState('');
    var errorMsg = errorMsgState[0];
    var setErrorMsg = errorMsgState[1];

    var bodyState = useState('');
    var experimentBody = bodyState[0];
    var setExperimentBody = bodyState[1];

    // Original body HTML (with app/download.php img src), used by the placer to
    // rebuild the body without clobbering real image sources.
    var rawBodyState = useState('');
    var rawBody = rawBodyState[0];
    var setRawBody = rawBodyState[1];

    var showPlacerState = useState(false);
    var showPlacer = showPlacerState[0];
    var setShowPlacer = showPlacerState[1];

    // Which addon panels are currently open (id -> true).
    var openAddonsState = useState({});
    var openAddons = openAddonsState[0];
    var setOpenAddons = openAddonsState[1];

    function toggleAddon(id) {
        var next = Object.assign({}, openAddons);
        if (next[id]) delete next[id]; else next[id] = true;
        setOpenAddons(next);
    }

    var savingBodyState = useState(false);
    var savingBody = savingBodyState[0];
    var setSavingBody = savingBodyState[1];

    var uploadsState = useState([]);
    var allUploads = uploadsState[0];
    var setAllUploads = uploadsState[1];
    var existingUploads = useMemo(function () {
        return allUploads.filter(function (u) {
            // SVG is left out: it can carry script, and the proxy no
            // longer serves it as an image (it comes back as a download).
            var isImageType = u.type && u.type.indexOf('image/') === 0 && u.type !== 'image/svg+xml';
            var isImageExt = /\.(jpg|jpeg|png|gif|webp|bmp)$/i.test(u.real_name);
            return isImageType || isImageExt;
        });
    }, [allUploads]);

    var showBodyState = useState(false);
    var showBody = showBodyState[0];
    var setShowBody = showBodyState[1];

    var showImagesState = useState(false);
    var showExistingImages = showImagesState[0];
    var setShowExistingImages = showImagesState[1];

    var loadingState = useState(true);
    var loadingDetails = loadingState[0];
    var setLoadingDetails = loadingState[1];

    var detailsErrorState = useState(null);
    var detailsError = detailsErrorState[0];
    var setDetailsError = detailsErrorState[1];

    var zoomState = useState(100);
    var zoomLevel = zoomState[0];
    var setZoomLevel = zoomState[1];

    // 画像リサイズ設定
    var keepRatioState = useState(true);
    var keepRatio = keepRatioState[0];
    var setKeepRatio = keepRatioState[1];

    var resizeHeightState = useState(256);
    var resizeHeight = resizeHeightState[0];
    var setResizeHeight = resizeHeightState[1];

    var resizeWidthState = useState(256);
    var resizeWidth = resizeWidthState[0];
    var setResizeWidth = resizeWidthState[1];

    // Crop State
    var editingIndexState = useState(null);
    var editingIndex = editingIndexState[0];
    var setEditingIndex = editingIndexState[1];

    useEffect(function () {
        loadExperimentDetails();
    }, [experiment.id]);

    useEffect(function () {
        api.getLLMStatus().then(function (s) {
            setLlmEnabled(!!(s && s.enabled));
            setLlmNotice(s && s.transient ? s : null);
        });
    }, []);

    function updateBody(body, uploads) {
        // Rewrite display images to lazy placeholders without changing the saved HTML.
        setExperimentBody(rewriteBodyForLazyImages(body, uploads));
        setRawBody(body);
    }

    async function loadExperimentDetails() {
        setLoadingDetails(true);
        try {
            var expDetails = await api.getExperiment(experiment.id);
            var uploads = await api.getUploads(experiment.id);
            if (!Array.isArray(uploads)) throw new TypeError('Expected an upload list');
            updateBody(expDetails.body ?? '', uploads);
            setAllUploads(uploads);
            setDetailsError(null);
        } catch (err) {
            console.error('Failed to load experiment details:', err);
            setDetailsError(err);
        } finally {
            setLoadingDetails(false);
        }
    }

    async function guardedPatch(newBody) {
        var conflict = await patchBodyIfUnchanged(rawBody, async function () {
            try {
                var expDetails = await api.getExperiment(experiment.id);
                return expDetails.body ?? '';
            } catch (err) {
                throw new Error(codedErrorMessage(err, lang) || t.bodyCheckError);
            }
        }, function () {
            return api.patchExperiment(experiment.id, { body: newBody });
        });
        if (conflict) {
            updateBody(conflict.body, allUploads);
            throw new Error(t.bodyChanged);
        }
    }

    // Save the body rebuilt by BodyPlacer (with new [imageNN] placeholders)
    // back to eLabFTW, then reload so the preview reflects the change.
    function handleSavePlacements(newBody) {
        setSavingBody(true);
        setStatus(null);
        guardedPatch(newBody)
            .then(function () {
                setSavingBody(false);
                loadExperimentDetails();
            })
            .catch(function (err) {
                setSavingBody(false);
                var msg = codedErrorMessage(err, lang) || ((err.response && err.response.data && err.response.data.message) || err.message || 'Error');
                setErrorMsg(t.placeholdersSaveFailed + msg);
                setStatus('error');
            });
    }

    function handleFileChange(e) {
        var selectedFiles = Array.from(e.target.files);
        if (selectedFiles.length > 0) {
            var newFiles = files.concat(selectedFiles);
            setFiles(newFiles);
            var newPreviews = selectedFiles.map(function (file) { return URL.createObjectURL(file); });
            setPreviews(previews.concat(newPreviews));
            setComments(comments.concat(selectedFiles.map(function () { return ''; })));
            var blanks = selectedFiles.map(function () { return null; });
            setAiMeta(aiMeta.concat(blanks));
            setAiErrors(aiErrors.concat(blanks));
            setStatus(null);
        }
        e.target.value = '';
    }

    function handleRemoveFile(index) {
        URL.revokeObjectURL(previews[index]);
        var newFiles = files.filter(function (_, i) { return i !== index; });
        var newPreviews = previews.filter(function (_, i) { return i !== index; });
        setFiles(newFiles);
        setPreviews(newPreviews);
        function keep(_, i) { return i !== index; }
        setComments(comments.filter(keep));
        setAiMeta(aiMeta.filter(keep));
        setAiErrors(aiErrors.filter(keep));
        var job = generation.current;
        if (job && job.index === index) {
            generation.current = null;
            setGenIndex(null);
        } else if (job && job.index > index) {
            job.index -= 1;
            setGenIndex(job.index);
        }
    }

    function handleMoveFile(index, direction) {
        var target = index + direction;
        if (target < 0 || target >= files.length) return;

        function swap(list) {
            var next = list.slice();
            next[index] = list[target];
            next[target] = list[index];
            return next;
        }
        setFiles(swap(files));
        setPreviews(swap(previews));
        setComments(swap(comments));
        setAiMeta(swap(aiMeta));
        setAiErrors(swap(aiErrors));
        var job = generation.current;
        if (job && (job.index === index || job.index === target)) {
            job.index = job.index === index ? target : index;
            setGenIndex(job.index);
        }
    }

    function clearFiles() {
        previews.forEach(function (url) { URL.revokeObjectURL(url); });
        setFiles([]);
        setPreviews([]);
        setComments([]);
        setAiMeta([]);
        setAiErrors([]);
        generation.current = null;
        setGenIndex(null);
    }

    function handleClearAll() {
        clearFiles();
        setStatus(null);
    }

    function setAt(setList, index, value) {
        setList(function (prev) {
            var next = prev.slice();
            next[index] = value;
            return next;
        });
    }

    // Ask the vision model for an image caption. mode: 'short' (1-2 sentences)
    // or 'long' (a fuller description). Fills the comment box for that image.
    function generateComment(index, mode) {
        if (generation.current) return;
        // Prompt language follows the app language (from useLang at the top).
        var prompts = {
            ja: {
                short: 'この画像について、1〜2文の簡潔なコメント（キャプション）を書いてください。前置きは不要で、コメント本文のみを日本語で出力してください。',
                long: 'この画像について、詳しめのコメント（3〜5文程度）を書いてください。何が写っているか、特徴などを説明してください。前置きや箇条書きは不要で、コメント本文のみを日本語で出力してください。'
            },
            en: {
                short: 'Write a concise 1-2 sentence caption for this image. Output only the caption, with no preamble.',
                long: 'Write a detailed comment about this image (3-5 sentences), describing what is shown and its notable features. Output only the comment, with no preamble or bullet points.'
            }
        };
        var prompt = (prompts[lang] || prompts.en)[mode === 'long' ? 'long' : 'short'];
        var job = { index: index };
        generation.current = job;
        setGenIndex(index);
        setAt(setAiErrors, index, null);
        prepareAIImages([files[index]]).then(function (images) {
            if (generation.current !== job) return;
            return api.askLLM(prompt, images, null, lang);
        }).then(function (res) {
            if (generation.current !== job) return;
            var comment = (res.answer || '').trim();
            setAt(setComments, job.index, comment);
            setAt(setAiMeta, job.index, nextAiMeta({
                label: res.label, model: res.model_source === 'unknown' ? null : res.model
            }, comment));
        }).catch(function (err) {
            if (generation.current === job) {
                setAt(setAiErrors, job.index, { code: err.code, args: err.args, status: err.status });
            }
        }).finally(function () {
            if (generation.current === job) {
                generation.current = null;
                setGenIndex(null);
            }
        });
    }

    function handleEditClick(index) {
        setEditingIndex(index);
    }

    function handleCropCancel() {
        setEditingIndex(null);
    }

    function handleCropComplete(croppedBlob) {
        if (editingIndex === null) return;

        // Create new File from Blob (preserve original name)
        var originalFile = files[editingIndex];
        var newFile = new File([croppedBlob], originalFile.name, { type: croppedBlob.type });

        // Update files array
        var newFiles = files.slice();
        newFiles[editingIndex] = newFile;
        setFiles(newFiles);

        // Update previews
        var oldPreview = previews[editingIndex];
        URL.revokeObjectURL(oldPreview); // Cleanup old
        var newPreview = URL.createObjectURL(croppedBlob);
        var newPreviews = previews.slice();
        newPreviews[editingIndex] = newPreview;
        setPreviews(newPreviews);

        setEditingIndex(null);
    }

    function getImageDimensions(file) {
        return new Promise(function (resolve) {
            var img = new Image();
            img.onload = function () {
                var width = img.naturalWidth;
                var height = img.naturalHeight;
                URL.revokeObjectURL(img.src);
                resolve({ width: width, height: height });
            };
            img.onerror = function () {
                URL.revokeObjectURL(img.src);
                resolve(null);
            };
            img.src = URL.createObjectURL(file);
        });
    }

    function finishUpload(uploadedImages, successCount, errors) {
        if (uploadedImages.length === 0) {
            setErrorMsg(errors.join(', ') || 'All uploads failed.');
            setStatus('error');
            setUploading(false);
            return;
        }
        api.getExperiment(experiment.id)
            .then(function (expDetails) {
                var currentBody = expDetails.body || '';
                var htmlToAppend = '';

                function findAllPlaceholders(body) {
                    var placeholders = [];
                    var regex = /\[image(\d+)\]/gi;   // (\d+) not (0*)(\d+): no ambiguous backtracking on long zero runs
                    var match;
                    while ((match = regex.exec(body)) !== null) {
                        placeholders.push({
                            full: match[0],
                            number: parseInt(match[1], 10),
                            index: match.index
                        });
                    }
                    placeholders.sort(function (a, b) { return a.number - b.number; });
                    return placeholders;
                }

                uploadedImages.forEach(function (img) {
                    var placeholders = findAllPlaceholders(currentBody);

                    // Determine if this placeholder is inside a table cell
                    var isInsideTableCell = false;
                    var placeholderIndex = -1;
                    if (placeholders.length > 0) {
                        var placeholder = placeholders[0];
                        placeholderIndex = placeholder.index;
                        var beforePlaceholder = currentBody.substring(0, placeholderIndex);
                        var lastTdOpen = Math.max(beforePlaceholder.lastIndexOf('<td'), beforePlaceholder.lastIndexOf('<th'));
                        var lastTdClose = Math.max(beforePlaceholder.lastIndexOf('</td'), beforePlaceholder.lastIndexOf('</th'));
                        isInsideTableCell = lastTdOpen > lastTdClose;
                    }

                    // Use 'block' for table cells (one image per cell), 'inline-block' for free text (side by side)
                    var displayStyle = isInsideTableCell ? 'display: block;' : 'display: inline-block; vertical-align: top;';
                    var imgStyle = keepRatio
                        ? 'height: ' + resizeHeight + 'px !important; width: auto !important; max-width: none !important; ' + displayStyle
                        : 'height: ' + resizeHeight + 'px !important; width: ' + resizeWidth + 'px !important; max-width: none !important; ' + displayStyle;
                    // File names come back from the eLabFTW server: escape them like the comment below.
                    var imgTag = '<img src="app/download.php?f=' + escapeHtml(img.fileName) + '" alt="' + escapeHtml(img.realName) + '" style="' + imgStyle + '" />';

                    // Attach the per-image comment as a caption right below the image.
                    if (img.comment && img.comment.trim()) {
                        imgTag = imgTag + '<span style="display:block;font-size:13px;color:#3B4953;margin-top:4px;white-space:pre-wrap;">' + escapeHtml(img.comment.trim() + formatLlmTag(img.aiMeta)) + '</span>';
                    }

                    if (placeholders.length > 0) {
                        var placeholder = placeholders[0];
                        placeholderIndex = placeholder.index;

                        // Re-check if placeholder is inside a table cell (for table modifications)
                        var beforePlaceholder = currentBody.substring(0, placeholderIndex);
                        var lastTdOpen = Math.max(beforePlaceholder.lastIndexOf('<td'), beforePlaceholder.lastIndexOf('<th'));
                        var lastTdClose = Math.max(beforePlaceholder.lastIndexOf('</td'), beforePlaceholder.lastIndexOf('</th'));

                        isInsideTableCell = lastTdOpen > lastTdClose;

                        if (isInsideTableCell) {
                            // Find and modify the parent table to use table-layout: auto and remove fixed width
                            var lastTableOpen = beforePlaceholder.lastIndexOf('<table');
                            if (lastTableOpen !== -1) {
                                var tableTagEnd = currentBody.indexOf('>', lastTableOpen);
                                var tableTag = currentBody.substring(lastTableOpen, tableTagEnd + 1);

                                var newTableTag;
                                if (tableTag.indexOf('style=') !== -1) {
                                    // Table has existing style - remove fixed width and set table-layout: auto
                                    newTableTag = tableTag.replace(/style="([^"]*)"/, function (match, existingStyle) {
                                        var cleanedStyle = existingStyle
                                            .replace(/table-layout:\s*[^;]+;?\s*/gi, '')
                                            .replace(/\bwidth:\s*[^;]+;?\s*/gi, '')
                                            .replace(/max-width:\s*[^;]+;?\s*/gi, '');
                                        return 'style="' + cleanedStyle.trim() + ' table-layout: auto !important; width: auto !important; max-width: none !important;"';
                                    });
                                } else {
                                    // Table has no style - add style attribute
                                    newTableTag = tableTag.replace(/>$/, ' style="table-layout: auto !important; width: auto !important; max-width: none !important;">');
                                }

                                // Also remove width attribute if present (not in style)
                                newTableTag = newTableTag.replace(/\s+width="[^"]*"/gi, '');

                                if (newTableTag !== tableTag) {
                                    currentBody = currentBody.substring(0, lastTableOpen) + newTableTag + currentBody.substring(tableTagEnd + 1);
                                    // Recalculate indices after table modification
                                    var tableLengthDiff = newTableTag.length - tableTag.length;
                                    lastTdOpen += tableLengthDiff;
                                }
                            }

                            // Find the cell tag and remove fixed width/height constraints
                            var cellStartIndex = lastTdOpen;
                            var cellTagEnd = currentBody.indexOf('>', cellStartIndex);
                            var cellTag = currentBody.substring(cellStartIndex, cellTagEnd + 1);

                            // Calculate dimensions based on image size
                            var imgHeight = resizeHeight + 10;

                            var newCellTag;
                            if (cellTag.indexOf('style=') !== -1) {
                                // Cell has existing style - remove fixed width/height and add min values with !important
                                newCellTag = cellTag.replace(/style="([^"]*)"/, function (match, existingStyle) {
                                    // Remove existing min/max constraints but KEEP width to prevent shrinking
                                    var cleanedStyle = existingStyle
                                        // .replace(/\bwidth:\s*[^;]+;?\s*/gi, '') // Keep width!
                                        .replace(/\bheight:\s*[^;]+;?\s*/gi, '')
                                        .replace(/min-height:\s*[^;]+;?\s*/gi, '')
                                        .replace(/min-width:\s*[^;]+;?\s*/gi, '')
                                        .replace(/max-width:\s*[^;]+;?\s*/gi, '')
                                        .replace(/max-height:\s*[^;]+;?\s*/gi, '');

                                    // Calculate precise expected width based on resize settings
                                    var expectedWidth = 'fit-content';
                                    if (img.width && img.height) {
                                        if (keepRatio) {
                                            // Height is fixed to resizeHeight
                                            var ratio = img.width / img.height;
                                            var calculatedWidth = Math.round(resizeHeight * ratio);
                                            expectedWidth = calculatedWidth + 'px';
                                        } else {
                                            // Width is fixed to resizeWidth
                                            expectedWidth = resizeWidth + 'px';
                                        }
                                    }

                                    var newStyle = cleanedStyle.trim() + ' min-height: ' + imgHeight + 'px !important; height: auto !important; min-width: ' + expectedWidth + ' !important;';
                                    return 'style="' + newStyle.trim() + '"';
                                });
                            } else {
                                // Cell has no style - add style attribute
                                var expectedWidth = 'fit-content';
                                if (img.width && img.height) {
                                    if (keepRatio) {
                                        var ratio = img.width / img.height;
                                        var calculatedWidth = Math.round(resizeHeight * ratio);
                                        expectedWidth = calculatedWidth + 'px';
                                    } else {
                                        expectedWidth = resizeWidth + 'px';
                                    }
                                }
                                var styleAttr = 'style="min-height: ' + imgHeight + 'px !important; height: auto !important; min-width: ' + expectedWidth + ' !important;"';
                                newCellTag = cellTag.replace(/>$/, ' ' + styleAttr + '>');
                            }

                            // Also remove width attribute if present (not in style) -> KEEP width attribute!
                            // newCellTag = newCellTag.replace(/\s+width="[^"]*"/gi, '');
                            newCellTag = newCellTag.replace(/\s+height="[^"]*"/gi, '');

                            // Replace the cell tag
                            currentBody = currentBody.substring(0, cellStartIndex) + newCellTag + currentBody.substring(cellTagEnd + 1);
                        }

                        var specificRegex = new RegExp('\\[image0*' + placeholder.number + '\\]', 'gi');
                        currentBody = currentBody.replace(specificRegex, function () { return imgTag; });
                    } else {
                        var shortRegex = /\[\s*\]/i;
                        if (shortRegex.test(currentBody)) {
                            currentBody = currentBody.replace(shortRegex, function () { return imgTag; });
                        } else {
                            htmlToAppend = htmlToAppend + '<p>' + imgTag + '</p>';
                        }
                    }
                });
                var finalBody = currentBody + htmlToAppend;
                return api.patchExperiment(experiment.id, { body: finalBody });
            })
            .then(function () {
                if (errors.length > 0) {
                    setStatus('error');
                    setErrorMsg('Partial: ' + successCount + ' ok. Errors: ' + errors.join('; '));
                } else {
                    setStatus('success');
                    clearFiles();
                    loadExperimentDetails();
                }
                setUploading(false);
            })
            .catch(function (err) {
                var msg = codedErrorMessage(err, lang) || ((err.response && err.response.data && err.response.data.message) || err.message || 'Error');
                setErrorMsg(msg);
                setStatus('error');
                setUploading(false);
            });
    }


    function handleUpload() {
        if (files.length === 0) return;
        setUploading(true);
        setStatus(null);
        var successCount = 0;
        var errors = [];
        var uploadedImages = [];
        var dimensions = [];

        // Pre-calculate dimensions for all files
        Promise.all(files.map(getImageDimensions))
            .then(function (dims) {
                dimensions = dims;
                uploadNext(0);
            })
            .catch(function (err) {
                console.error('Error getting image dimensions:', err);
                uploadNext(0); // Proceed anyway
            });

        function uploadNext(index) {
            if (index >= files.length) {
                finishUpload(uploadedImages, successCount, errors);
                return;
            }
            var file = files[index];
            api.uploadFile(experiment.id, file)
                .then(function (uploadResp) {
                    var fileName = uploadResp && uploadResp.long_name;
                    if (!fileName) {
                        return api.getUploads(experiment.id).then(function (uploads) {
                            var match = uploads.find(function (u) { return u.real_name === file.name; });
                            if (match) fileName = match.long_name;
                            else if (uploads.length > 0) {
                                var sorted = uploads.slice().sort(function (a, b) { return b.id - a.id; });
                                fileName = sorted[0].long_name;
                            }
                            return { fileName: fileName, realName: (uploadResp && uploadResp.real_name) || file.name };
                        });
                    }
                    return { fileName: fileName, realName: (uploadResp && uploadResp.real_name) || file.name };
                })
                .then(function (result) {
                    if (!result.fileName) throw new Error('Failed to resolve filename');
                    // Add dimensions to result if available
                    if (dimensions[index]) {
                        result.width = dimensions[index].width;
                        result.height = dimensions[index].height;
                    }
                    result.comment = comments[index] || '';
                    result.aiMeta = aiMeta[index];
                    uploadedImages.push(result);
                    successCount = successCount + 1;
                    uploadNext(index + 1);
                })
                .catch(function (err) {
                    errors.push(file.name + ': ' + (codedErrorMessage(err, lang) || err.message || 'Error'));
                    uploadNext(index + 1);
                });
        }
    }


    return (
        <div ref={rootRef} className="uploader-container" style={{ padding: '15px', backgroundColor: 'var(--color-lightest)', minHeight: '100vh' }}>
            <button
                onClick={function (e) {
                    e.preventDefault();
                    e.stopPropagation();
                    console.log('Back button clicked');
                    if (onBack) onBack();
                }}
                style={{
                    marginBottom: '20px',
                    padding: '12px 24px',
                    backgroundColor: 'var(--color-primary)',
                    color: 'white',
                    border: 'none',
                    borderRadius: '8px',
                    cursor: 'pointer',
                    fontSize: '16px',
                    fontWeight: '600',
                    display: 'inline-block'
                }}
            >
                {t.back}
            </button>
            <h3 style={{ color: 'var(--color-dark)', marginBottom: '15px' }}>{t.addImagesTo(experiment.title)}</h3>

            {/* 画像選択エリア */}
            <div style={{ margin: '20px 0' }}>
                <div style={{ border: '2px dashed var(--color-light)', padding: '20px', textAlign: 'center', borderRadius: '12px', backgroundColor: 'var(--color-white)' }}>
                    {/* Gallery / files picker (multiple). On iOS this also offers
                        Photo Library / Take Photo / Choose Files. */}
                    <input type="file" accept="image/*" multiple onChange={handleFileChange} id="fileInput" style={{ display: 'none' }} />
                    {/* Camera capture, so Android (and iOS) always have an explicit
                        "take a photo" option. */}
                    <input type="file" accept="image/*" capture="environment" onChange={handleFileChange} id="cameraInput" style={{ display: 'none' }} />
                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
                        <label htmlFor="fileInput" style={{ flex: 1, minWidth: '140px', display: 'block', padding: '12px', backgroundColor: 'var(--color-lightest)', cursor: 'pointer', borderRadius: '8px', color: 'var(--color-primary)', fontWeight: '500', fontSize: '14px' }}>
                            {t.selectImages}
                        </label>
                        <label htmlFor="cameraInput" style={{ flex: 1, minWidth: '140px', display: 'block', padding: '12px', backgroundColor: 'var(--color-lightest)', cursor: 'pointer', borderRadius: '8px', color: 'var(--color-primary)', fontWeight: '500', fontSize: '14px' }}>
                            {t.takePhoto}
                        </label>
                    </div>
                </div>
            </div>

            {/* 選択済み画像のプレビュー */}
            {previews.length > 0 && (
                <div style={{ marginBottom: '20px', padding: '15px', backgroundColor: 'var(--color-white)', borderRadius: '12px', border: '2px solid var(--color-light)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '10px' }}>
                        <span style={{ color: 'var(--color-dark)', fontWeight: '600' }}>{t.selectedCount(files.length)}</span>
                        <button
                            onClick={handleClearAll}
                            style={{ padding: '6px 12px', backgroundColor: 'var(--color-danger)', color: 'white', border: 'none', borderRadius: '6px', fontSize: '12px', cursor: 'pointer' }}
                        >
                            {t.clearAll}
                        </button>
                    </div>

                    {/* 画像リサイズ設定 */}
                    <div style={{ marginTop: '15px', padding: '12px', backgroundColor: 'var(--color-lightest)', borderRadius: '8px' }}>
                        <div style={{ fontWeight: '600', color: 'var(--color-dark)', marginBottom: '10px', fontSize: '14px' }}>{t.sizeSettings}</div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '10px' }}>
                            <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer' }}>
                                <input
                                    type="checkbox"
                                    checked={keepRatio}
                                    onChange={function (e) { setKeepRatio(e.target.checked); }}
                                    style={{ width: '18px', height: '18px', cursor: 'pointer' }}
                                />
                                <span style={{ color: 'var(--color-primary)', fontSize: '14px' }}>{t.keepRatio}</span>
                            </label>
                        </div>

                        <div style={{ display: 'flex', gap: '15px', flexWrap: 'wrap' }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                <span style={{ color: 'var(--color-primary)', fontSize: '13px', minWidth: '50px' }}>{t.height}</span>
                                <input
                                    type="number"
                                    value={resizeHeight}
                                    onChange={function (e) { setResizeHeight(parseInt(e.target.value, 10) || 256); }}
                                    min="50"
                                    max="2000"
                                    style={{
                                        width: '80px',
                                        padding: '6px 8px',
                                        border: '1px solid var(--color-light)',
                                        borderRadius: '6px',
                                        fontSize: '14px'
                                    }}
                                />
                                <span style={{ color: 'var(--color-light)', fontSize: '12px' }}>px</span>
                            </div>

                            {!keepRatio && (
                                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                    <span style={{ color: 'var(--color-primary)', fontSize: '13px', minWidth: '50px' }}>{t.width}</span>
                                    <input
                                        type="number"
                                        value={resizeWidth}
                                        onChange={function (e) { setResizeWidth(parseInt(e.target.value, 10) || 256); }}
                                        min="50"
                                        max="2000"
                                        style={{
                                            width: '80px',
                                            padding: '6px 8px',
                                            border: '1px solid var(--color-light)',
                                            borderRadius: '6px',
                                            fontSize: '14px'
                                        }}
                                    />
                                    <span style={{ color: 'var(--color-light)', fontSize: '12px' }}>px</span>
                                </div>
                            )}
                        </div>

                        <div style={{ marginTop: '8px', fontSize: '12px', color: 'var(--color-light)' }}>
                            {keepRatio
                                ? t.resizeInfoAuto(resizeHeight)
                                : t.resizeInfoWH(resizeWidth, resizeHeight)}
                        </div>
                    </div>

                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: '10px', marginTop: '15px' }}>
                        {previews.map(function (src, idx) {
                            return (
                                <div key={src} style={{ width: '100%' }}>
                                    <div style={{ position: 'relative', height: '100px', width: '100%' }}>
                                        <img src={src} alt={'Preview ' + idx} style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: '8px', border: '2px solid var(--color-light)' }} />

                                        {/* Order Badge - Top Left */}
                                        <div
                                            style={{
                                                position: 'absolute',
                                                top: '-8px',
                                                left: '-8px',
                                                minWidth: '24px',
                                                height: '24px',
                                                padding: '0 6px',
                                                borderRadius: '12px',
                                                backgroundColor: 'var(--color-primary)',
                                                color: 'white',
                                                border: '2px solid #fff',
                                                fontSize: '13px',
                                                fontWeight: 'bold',
                                                display: 'flex',
                                                alignItems: 'center',
                                                justifyContent: 'center',
                                                lineHeight: 1,
                                                zIndex: 100,
                                                boxShadow: '0 2px 4px rgba(0,0,0,0.2)'
                                            }}
                                            title={t.orderTitle}
                                        >
                                            {idx + 1}
                                        </div>

                                        {/* Move Buttons - Bottom Left */}
                                        <div style={{ position: 'absolute', bottom: '4px', left: '4px', display: 'flex', gap: '4px', zIndex: 100 }}>
                                            <button
                                                onClick={function () { handleMoveFile(idx, -1); }}
                                                disabled={idx === 0}
                                                style={{
                                                    width: '24px',
                                                    height: '24px',
                                                    borderRadius: '4px',
                                                    backgroundColor: idx === 0 ? '#c4c4c4' : 'var(--color-light)',
                                                    color: 'white',
                                                    border: '2px solid #fff',
                                                    cursor: idx === 0 ? 'default' : 'pointer',
                                                    fontSize: '12px',
                                                    fontWeight: 'bold',
                                                    display: 'flex',
                                                    alignItems: 'center',
                                                    justifyContent: 'center',
                                                    lineHeight: 1,
                                                    padding: 0,
                                                    boxShadow: '0 2px 4px rgba(0,0,0,0.3)'
                                                }}
                                                title={t.moveEarlier}
                                            >
                                                ◀
                                            </button>
                                            <button
                                                onClick={function () { handleMoveFile(idx, 1); }}
                                                disabled={idx === previews.length - 1}
                                                style={{
                                                    width: '24px',
                                                    height: '24px',
                                                    borderRadius: '4px',
                                                    backgroundColor: idx === previews.length - 1 ? '#c4c4c4' : 'var(--color-light)',
                                                    color: 'white',
                                                    border: '2px solid #fff',
                                                    cursor: idx === previews.length - 1 ? 'default' : 'pointer',
                                                    fontSize: '12px',
                                                    fontWeight: 'bold',
                                                    display: 'flex',
                                                    alignItems: 'center',
                                                    justifyContent: 'center',
                                                    lineHeight: 1,
                                                    padding: 0,
                                                    boxShadow: '0 2px 4px rgba(0,0,0,0.3)'
                                                }}
                                                title={t.moveLater}
                                            >
                                                ▶
                                            </button>
                                        </div>

                                        {/* Remove Button - Top Right (Debugging: Blue) */}
                                        <button
                                            onClick={function () { handleRemoveFile(idx); }}
                                            style={{
                                                position: 'absolute',
                                                top: '-8px',
                                                right: '-8px',
                                                width: '24px',
                                                height: '24px',
                                                borderRadius: '50%',
                                                backgroundColor: 'var(--color-danger)',
                                                color: 'white',
                                                border: 'none',
                                                cursor: 'pointer',
                                                fontSize: '14px',
                                                fontWeight: 'bold',
                                                display: 'flex',
                                                alignItems: 'center',
                                                justifyContent: 'center',
                                                lineHeight: 1,
                                                zIndex: 100,
                                                boxShadow: '0 2px 4px rgba(0,0,0,0.2)'
                                            }}
                                            title={t.remove}
                                        >
                                            ×
                                        </button>

                                        {/* Edit Button - Bottom Right (Inside Image) */}
                                        <button
                                            onClick={function () { handleEditClick(idx); }}
                                            style={{
                                                position: 'absolute',
                                                bottom: '4px',
                                                right: '4px',
                                                padding: '4px 8px',
                                                borderRadius: '4px',
                                                backgroundColor: 'var(--color-light)',
                                                color: 'white',
                                                border: '2px solid #fff',
                                                cursor: 'pointer',
                                                fontSize: '12px',
                                                fontWeight: 'bold',
                                                display: 'flex',
                                                alignItems: 'center',
                                                justifyContent: 'center',
                                                boxShadow: '0 2px 4px rgba(0,0,0,0.3)',
                                                zIndex: 100
                                            }}
                                            title={t.cropEdit}
                                        >
                                            {t.edit}
                                        </button>
                                    </div>

                                    <div style={{ fontSize: '10px', color: 'var(--color-primary)', marginTop: '4px', textAlign: 'center', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                        {files[idx] ? files[idx].name : ''}
                                    </div>

                                    {/* Per-image comment + optional AI generation */}
                                    <textarea
                                        value={comments[idx] || ''}
                                        onChange={function (e) {
                                            var text = e.target.value;
                                            setAt(setComments, idx, text);
                                            setAiMeta(function (prev) {
                                                var meta = nextAiMeta(prev[idx], text);
                                                if (meta === prev[idx]) return prev;
                                                var next = prev.slice();
                                                next[idx] = meta;
                                                return next;
                                            });
                                        }}
                                        placeholder={t.commentPlaceholder}
                                        rows={2}
                                        disabled={genIndex === idx}
                                        style={{ width: '100%', boxSizing: 'border-box', marginTop: '4px', padding: '5px 6px', borderRadius: '6px', border: '1px solid var(--color-light)', fontSize: '12px', resize: 'vertical' }}
                                    />
                                    {llmEnabled && isAddonEnabled('ai-qa') && (
                                        <div style={{ display: 'flex', gap: '4px', marginTop: '4px', alignItems: 'center' }}>
                                            <button
                                                onClick={function () { generateComment(idx, 'short'); }}
                                                disabled={genIndex !== null}
                                                style={{ flex: 1, padding: '5px 4px', backgroundColor: genIndex !== null ? '#c4c4c4' : 'var(--color-light)', color: 'white', border: 'none', borderRadius: '5px', fontSize: '11px', fontWeight: '600', cursor: genIndex !== null ? 'default' : 'pointer' }}
                                                title={t.aiShortTitle}
                                            >
                                                {genIndex === idx ? '...' : t.aiShort}
                                            </button>
                                            <button
                                                onClick={function () { generateComment(idx, 'long'); }}
                                                disabled={genIndex !== null}
                                                style={{ flex: 1, padding: '5px 4px', backgroundColor: genIndex !== null ? '#c4c4c4' : 'var(--color-primary)', color: 'white', border: 'none', borderRadius: '5px', fontSize: '11px', fontWeight: '600', cursor: genIndex !== null ? 'default' : 'pointer' }}
                                                title={t.aiLongTitle}
                                            >
                                                {genIndex === idx ? '...' : t.aiLong}
                                            </button>
                                        </div>
                                    )}
                                    {llmNotice && isAddonEnabled('ai-qa') && (
                                        <div style={{ color: '#8a6d3b', backgroundColor: '#fcf8e3', padding: '5px 6px', borderRadius: '8px', fontSize: '12px', marginTop: '4px' }}>
                                            {llmStatusMessage(llmNotice, lang)}
                                        </div>
                                    )}
                                    {aiErrors[idx] && (
                                        <div role="alert" style={{ color: 'var(--color-danger)', fontSize: '12px', marginTop: '4px' }}>
                                            {llmWorkError(aiErrors[idx], lang)}
                                        </div>
                                    )}
                                </div>
                            );
                        })}
                    </div>
                </div>
            )}
            {status === 'success' && <div style={{ color: 'var(--color-primary)', marginBottom: '10px', textAlign: 'center', padding: '12px', backgroundColor: 'var(--color-lightest)', borderRadius: '8px', fontWeight: '500' }}>{t.successMsg}</div>}
            {status === 'error' && <div style={{ color: 'var(--color-danger)', marginBottom: '10px', textAlign: 'center', padding: '12px', backgroundColor: 'var(--color-white)', borderRadius: '8px' }}>{t.errorPrefix}{errorMsg}</div>}
            {files.length > 0 && (
                <button onClick={handleUpload} disabled={uploading} style={{ width: '100%', padding: '15px', backgroundColor: 'var(--color-primary)', color: 'white', border: 'none', borderRadius: '8px', fontSize: '18px', fontWeight: '600' }}>
                    {uploading ? t.uploadingN(files.length) : t.uploadInsert}
                </button>
            )}


            <div style={{ marginTop: '30px', borderTop: '2px solid var(--color-light)', paddingTop: '20px' }}>
                <div style={{ display: 'flex', gap: '10px', marginBottom: '15px', flexWrap: 'wrap' }}>
                    <button onClick={function () { setShowBody(!showBody); }} style={{ flex: 1, padding: '12px', backgroundColor: showBody ? 'var(--color-primary)' : 'var(--color-light)', color: 'white', border: 'none', borderRadius: '8px', cursor: 'pointer', minWidth: '140px', fontWeight: '500' }}>
                        {showBody ? t.hideNote : t.showNote}
                    </button>
                    <button onClick={function () { setShowExistingImages(!showExistingImages); }} style={{ flex: 1, padding: '12px', backgroundColor: showExistingImages ? 'var(--color-primary)' : 'var(--color-light)', color: 'white', border: 'none', borderRadius: '8px', cursor: 'pointer', minWidth: '140px', fontWeight: '500' }}>
                        {showExistingImages ? t.hideAttachments : t.showAttachments(existingUploads.length)}
                    </button>
                    <button onClick={function () { setShowPlacer(!showPlacer); }} style={{ flex: 1, padding: '12px', backgroundColor: showPlacer ? 'var(--color-primary)' : 'var(--color-light)', color: 'white', border: 'none', borderRadius: '8px', cursor: 'pointer', minWidth: '140px', fontWeight: '500' }}>
                        {showPlacer ? t.closePlacement : t.placeSlots}
                    </button>
                    {getAddons().filter(function (a) { return a.scope !== 'global' && isAddonEnabled(a.id) && (!a.requiresLLM || llmEnabled); }).map(function (addon) {
                        var open = !!openAddons[addon.id];
                        return (
                            <button key={addon.id} onClick={function () { toggleAddon(addon.id); }} style={{ flex: 1, padding: '12px', backgroundColor: open ? 'var(--color-primary)' : 'var(--color-light)', color: 'white', border: 'none', borderRadius: '8px', cursor: 'pointer', minWidth: '140px', fontWeight: '500' }}>
                                {(addon.label[lang] || addon.label.en)}
                            </button>
                        );
                    })}
                </div>
                {loadingDetails && <div style={{ textAlign: 'center', color: 'var(--color-primary)', padding: '20px' }}>{t.loading}</div>}
                {!loadingDetails && detailsError && (
                    <div style={{ color: 'var(--color-danger)', marginBottom: '15px' }}>
                        <p role="alert">{codedErrorMessage(detailsError, lang) || t.detailsLoadError}</p>
                        <button type="button" onClick={loadExperimentDetails}>{t.reloadDetails}</button>
                    </div>
                )}
                {showBody && !loadingDetails && (
                    <div style={{ marginBottom: '20px', padding: '15px', backgroundColor: 'var(--color-white)', borderRadius: '12px', border: '2px solid var(--color-light)' }}>
                        <h4 style={{ marginTop: 0, marginBottom: '10px', color: 'var(--color-dark)' }}>{t.noteContentTitle}</h4>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '10px', padding: '10px', backgroundColor: 'var(--color-lightest)', borderRadius: '8px' }}>
                            <span style={{ fontSize: '12px', color: 'var(--color-primary)', minWidth: '30px' }}>100%</span>
                            <input
                                type="range"
                                min="100"
                                max="300"
                                value={zoomLevel}
                                onChange={function (e) { setZoomLevel(parseInt(e.target.value, 10)); }}
                                style={{ flex: 1, cursor: 'pointer' }}
                            />
                            <span style={{ fontSize: '12px', color: 'var(--color-primary)', minWidth: '30px' }}>300%</span>
                            <span style={{ fontSize: '12px', color: 'var(--color-primary)', fontWeight: 'bold', minWidth: '40px' }}>{zoomLevel}%</span>
                        </div>
                        {experimentBody ? (
                            <div style={{ maxHeight: '400px', overflowX: 'auto', overflowY: 'auto' }}>
                                <div
                                    dangerouslySetInnerHTML={{ __html: sanitizeNoteHtml(collapseAccordions(experimentBody)) }}
                                    style={{
                                        fontSize: '14px',
                                        lineHeight: '1.6',
                                        wordBreak: 'break-word',
                                        width: zoomLevel + '%',
                                        minWidth: '100%',
                                        // The saved note assumes a light document (pale block
                                        // backgrounds, dark text), so always render it on light
                                        // "paper" regardless of the app theme.
                                        backgroundColor: '#ffffff',
                                        color: '#3B4953',
                                        padding: '10px',
                                        borderRadius: '6px',
                                        // Clip: note styling must never paint outside this box.
                                        overflow: NOTE_CONTAINER_STYLE.overflow,
                                        contain: NOTE_CONTAINER_STYLE.contain
                                    }}
                                    className="note-content-body"
                                />
                                <style dangerouslySetInnerHTML={{ __html:
                                    '.note-content-body img { max-width: 100%; height: auto !important; width: auto !important; }' +
                                    /* eLabFTW accordions (TinyMCE <details>) start closed; the native <summary>
                                       opens/closes a section on tap. */
                                    '.note-content-body details > summary { cursor: pointer; font-weight: 600; }'
                                }} />
                            </div>
                        ) : (
                            <p style={{ color: 'var(--color-light)', fontStyle: 'italic' }}>{t.noContent}</p>
                        )}
                    </div>
                )}
                {showPlacer && !loadingDetails && !detailsError && (
                    <div style={{ marginBottom: '20px', padding: '15px', backgroundColor: 'var(--color-white)', borderRadius: '12px', border: '2px solid var(--color-light)' }}>
                        <h4 style={{ marginTop: 0, marginBottom: '10px', color: 'var(--color-dark)' }}>{t.imagePlacementTitle}</h4>
                        <BodyPlacer
                            rawBody={rawBody}
                            displayBody={experimentBody}
                            saving={savingBody}
                            onSave={handleSavePlacements}
                            lang={lang}
                        />
                    </div>
                )}
                {getAddons().filter(function (a) { return a.scope !== 'global' && isAddonEnabled(a.id) && (!a.requiresLLM || llmEnabled); }).map(function (addon) {
                    if (!openAddons[addon.id] || loadingDetails || detailsError) return null;
                    var AddonComponent = addon.Component;
                    return (
                        <div key={addon.id} style={{ marginBottom: '20px', padding: '15px', backgroundColor: 'var(--color-white)', borderRadius: '12px', border: '2px solid var(--color-light)' }}>
                            <h4 style={{ marginTop: 0, marginBottom: '10px', color: 'var(--color-dark)' }}>{addon.label[lang] || addon.label.en}</h4>
                            <AddonComponent
                                api={api}
                                experiment={experiment}
                                existingImages={existingUploads}
                                newFiles={files}
                                newPreviews={previews}
                                rawBody={rawBody}
                                displayBody={experimentBody}
                                guardedPatch={guardedPatch}
                                onSaved={loadExperimentDetails}
                                lang={lang}
                            />
                        </div>
                    );
                })}
                {showExistingImages && !loadingDetails && (
                    <div style={{ marginBottom: '20px', padding: '15px', backgroundColor: 'var(--color-white)', borderRadius: '12px', border: '2px solid var(--color-light)' }}>
                        <h4 style={{ marginTop: 0, marginBottom: '10px', color: 'var(--color-dark)' }}>{t.attachedImages(existingUploads.length)}</h4>
                        {existingUploads.length > 0 ? (
                            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(120px, 1fr))', gap: '10px' }}>
                                {existingUploads.map(function (upload) {
                                    return (
                                        <div key={upload.id} style={{ textAlign: 'center' }}>
                                            <AuthImage
                                                api={api}
                                                experimentId={experiment.id}
                                                uploadId={upload.id}
                                                alt={upload.real_name}
                                                style={{ width: '100%', height: '100px', objectFit: 'cover', borderRadius: '8px', border: '2px solid var(--color-light)' }}
                                            />
                                            <div style={{ fontSize: '11px', color: 'var(--color-primary)', marginTop: '4px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{upload.real_name}</div>
                                        </div>
                                    );
                                })}
                            </div>
                        ) : (
                            <p style={{ color: 'var(--color-light)', fontStyle: 'italic' }}>{t.noImagesAttached}</p>
                        )}
                    </div>
                )}
            </div>

            {/* Cropper Modal */}
            {editingIndex !== null && previews[editingIndex] && (
                <ImageCropper
                    imageSrc={previews[editingIndex]}
                    onCancel={handleCropCancel}
                    onCropComplete={handleCropComplete}
                />
            )}
        </div>
    );
}

export default Uploader;
