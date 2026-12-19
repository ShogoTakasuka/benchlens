/* Pure decision function: DOM collection and time are deliberately separate. */
function checkDemoAiButtons(snapshot, url, noai) {
  if (noai && url.startsWith(noai)) return {checked: false, missing: []};
  const groups = [
    ['Ask AI about Images', '画像についてAIに質問'],
    ['OCR Note to Experiment', 'ノートOCRを実験に取込'],
    ['Compare / Classify / Critique', '比較・分類・批評']
  ];
  const titles = [
    ['AI: short comment (1-2 sentences)', 'AI: 短いコメント（1〜2文）'],
    ['AI: long comment', 'AI: 長いコメント']
  ];
  let checked = false;
  const missing = [];
  for (const uploader of snapshot) {
    if (!['📁 Select Images', '📁 画像を選択'].includes(uploader.select)) continue;
    const absent = groups.filter(g => !g.some(label => uploader.buttons.includes(label)));
    missing.push(...absent.map(g => g[0]));
    // The three enabled workspace addons include ai-qa. With selected-image
    // caption textareas, Uploader's llmEnabled && isAddonEnabled('ai-qa')
    // condition must therefore hold. Titles survive generation's '...' text.
    for (const caption of uploader.captions) {
      missing.push(...titles.filter(g => !g.some(t => caption.includes(t))).map(g => g[0]));
    }
    if (!absent.length && !missing.length) checked = true;
  }
  return {checked, missing};
}
if (typeof module !== 'undefined') module.exports = {checkDemoAiButtons};
