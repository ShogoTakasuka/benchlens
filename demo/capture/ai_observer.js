(() => {
  if (location.origin === "https://elabftw-demo:8080") return;
  window.__demoAiMissing = false;
  window.__demoAiButtonsChecked = false;
  window.__demoAiMissingLabels = [];
  const noai = __NOAI_URL__;
  let verified = false;
  let rootNode = null;
  let lastPublished = "";
  const documentId = String(performance.timeOrigin);
  const intervals = [];
  let missingSince = null;
  let ready = false;
  window.__demoAiReadyEpoch = null;
  const evidence = () => ({checked: window.__demoAiButtonsChecked,
    missing: window.__demoAiMissing, labels: window.__demoAiMissingLabels,
    document: documentId,
    intervals: missingSince === null ? intervals : [...intervals, [missingSince, Date.now()]],
    ready});
  const visible = el => !!el.getClientRects().length &&
    getComputedStyle(el).visibility !== 'hidden';
  const snapshot = () => [...document.querySelectorAll('.uploader-container')]
    .filter(visible).map(root => ({
      select: [...root.querySelectorAll('label[for="fileInput"]')]
        .filter(visible).map(el => el.textContent.trim())[0],
      buttons: [...root.querySelectorAll('button')].filter(visible).map(el => el.textContent.trim()),
      captions: [...root.querySelectorAll('textarea')].filter(el => visible(el) &&
        ['Comment (optional)', 'コメント（任意）'].includes(el.placeholder))
        .map(el => [...el.parentElement.querySelectorAll('button[title]')]
          .filter(visible).map(b => b.title))
    }));
  const publish = () => {
    const result = evidence();
    const serialized = JSON.stringify(result);
    if (serialized !== lastPublished) {
      lastPublished = serialized;
      window.__demoAiRecord(result);
    }
  };
  window.__demoCheckAiButtons = (force = false) => {
    const data = snapshot();
    const result = checkDemoAiButtons(data, location.href, noai);
    const uploader = !(noai && location.href.startsWith(noai)) && data.some(u =>
      ['📁 Select Images', '📁 画像を選択'].includes(u.select));
    const now = Date.now();
    if (uploader && result.missing.length) {
      if (missingSince === null) missingSince = now;
    } else if (missingSince !== null) {
      intervals.push([missingSince, now]);
      missingSince = null;
    }
    if (result.checked && !ready) window.__demoAiReadyEpoch = now;
    ready = result.checked;
    const currentRoot = uploader ? [...document.querySelectorAll('.uploader-container')]
      .find(visible) : null;
    if (currentRoot !== rootNode) {
      if (rootNode && !verified) {
        window.__demoAiMissing = true;
        window.__demoAiMissingLabels = ['Uploader closed before AI buttons were verified'];
      }
      rootNode = currentRoot;
      verified = false;
    }
    // Initial hydration is awaited and cut by the capture helper. Regressions
    // after verification and an unfinished hydration at capture end still fail.
    if (result.missing.length && (force || verified)) {
      window.__demoAiMissing = true;
      window.__demoAiMissingLabels = result.missing;
    }
    if (result.checked) {
      verified = true;
      window.__demoAiButtonsChecked = true;
    }
    publish();
    return evidence();
  };
  new MutationObserver(() => window.__demoCheckAiButtons()).observe(document, {
    subtree: true, childList: true, characterData: true, attributes: true
  });
  // Keep evidence across navigation and page.close(), not just live documents.
  addEventListener('pagehide', () => { window.__demoCheckAiButtons(true); });
})();
