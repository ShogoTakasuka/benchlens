# デモ素材の一覧

データ(demo/seed)を変えた時は、実験の一覧などデータが映る id(connect、experiments、extras-lang、placement)を、アプリの変更の有無(stale-ids.py)とは別に撮り直す。

試料の名前(Homo-X、Homo-Y、XY-50)とノートの内容は、デモのための架空のもので、実際の試料の中身を表さない。

api-key と upload には eLabFTW(Deltablot SASU、AGPL-3.0)の画面が含まれます。
Lato: SIL OFL 1.1、Copyright (c) 2010-2014 Łukasz Dziedzic with Reserved Font Name Lato、eLabFTW 6.0.9 と 6.1.0 で同梱を確認。
Font Awesome Free 6.4.2 by @fontawesome - https://fontawesome.com、License https://fontawesome.com/license/free (Icons: CC BY 4.0, Fonts: SIL OFL 1.1, Code: MIT)。
eLabFTW 6.0.9 と 6.1.0(2026-12-01)の web/assets/ の main.min.css と fonts/OFL.txt で確認。
Font Awesome Brands のアイコン(GitHub のロゴを含む)はフッタごと切り落として映しません。

<!-- elab-fonts -->
撮影で実際に検出された family (report の elab_font_families):
- api-key/en: Font Awesome 6 Brands Regular, Font Awesome 6 Free Solid, Lato, Noto Sans, Noto Sans CJK JP
- api-key/ja: Font Awesome 6 Brands Regular, Font Awesome 6 Free Solid, Lato, Noto Sans, Noto Sans CJK JP
- upload/en: Font Awesome 6 Brands Regular, Font Awesome 6 Free Solid, Lato, Noto Sans, Noto Sans CJK JP
- upload/ja: Font Awesome 6 Brands Regular, Font Awesome 6 Free Solid, Lato, Noto Sans, Noto Sans CJK JP
<!-- /elab-fonts -->

| id | 言語 | 機能 | ファイル | 使った写真 | 撮影日 | アプリの版 | AI のモデル名 | 省いた待ち時間 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| accounts | en | Account registration | [accounts.gif](en/accounts.gif), [accounts.png](en/accounts.png) | なし | 2026-12-04T09:59:17+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.043 秒 |
| accounts | ja | Account registration | [accounts.gif](ja/accounts.gif), [accounts.png](ja/accounts.png) | なし | 2026-12-04T09:59:40+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.048 秒 |
| accounts-delete | en | Delete profile and account | [accounts-delete.gif](en/accounts-delete.gif), [accounts-delete.png](en/accounts-delete.png) | なし | 2026-12-04T09:58:27+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.057 秒 |
| accounts-delete | ja | Delete profile and account | [accounts-delete.gif](ja/accounts-delete.gif), [accounts-delete.png](ja/accounts-delete.png) | なし | 2026-12-04T09:58:52+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.052 秒 |
| ai-off | en | AI features are opt-in | [ai-off-disabled.png](en/ai-off-disabled.png), [ai-off-enabled.png](en/ai-off-enabled.png) | P3 | 2026-12-04T10:00:02+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 0.000 秒 |
| ai-off | ja | AI features are opt-in | [ai-off-disabled.png](ja/ai-off-disabled.png), [ai-off-enabled.png](ja/ai-off-enabled.png) | P3 | 2026-12-04T10:00:26+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 0.000 秒 |
| ai-output | en | Answer language and placement | [ai-output.gif](en/ai-output.gif), [ai-output.png](en/ai-output.png) | P3 | 2026-12-04T10:00:50+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 7.981 秒 |
| ai-output | ja | Answer language and placement | [ai-output.gif](ja/ai-output.gif), [ai-output.png](ja/ai-output.png) | P3 | 2026-12-04T10:01:28+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 2.707 秒 |
| api-key | en | API key | [api-key.gif](en/api-key.gif), [api-key.png](en/api-key.png) | なし | 2026-12-04T10:02:02+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 2.069 秒 |
| api-key | ja | API key | [api-key.gif](ja/api-key.gif), [api-key.png](ja/api-key.png) | なし | 2026-12-04T10:02:37+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 2.112 秒 |
| ask-ai | en | Ask AI | [ask-ai.gif](en/ask-ai.gif), [ask-ai.png](en/ask-ai.png) | P3 | 2026-12-04T10:03:09+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 3.182 秒 |
| ask-ai | ja | Ask AI | [ask-ai.gif](ja/ask-ai.gif), [ask-ai.png](ja/ask-ai.png) | P3 | 2026-12-04T10:03:47+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 3.129 秒 |
| caption | en | Captions | [caption.gif](en/caption.gif), [caption.png](en/caption.png) | P3 | 2026-12-04T10:34:02+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 6.118 秒 |
| caption | ja | Captions | [caption.gif](ja/caption.gif), [caption.png](ja/caption.png) | P3 | 2026-12-04T10:34:40+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 4.107 秒 |
| choose-llm | en | Choose an LLM | [choose-llm.gif](en/choose-llm.gif), [choose-llm.png](en/choose-llm.png) | なし | 2026-12-04T10:05:37+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.066 秒 |
| choose-llm | ja | Choose an LLM | [choose-llm.gif](ja/choose-llm.gif), [choose-llm.png](ja/choose-llm.png) | なし | 2026-12-04T10:06:02+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.078 秒 |
| classify | en | Classify | [classify.gif](en/classify.gif), [classify.png](en/classify.png) | P4, P5, P6 | 2026-12-04T10:06:26+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 10.218 秒 |
| classify | ja | Classify | [classify.gif](ja/classify.gif), [classify.png](ja/classify.png) | P4, P5, P6 | 2026-12-04T10:07:08+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 10.578 秒 |
| compare | en | Compare | [compare.gif](en/compare.gif), [compare.png](en/compare.png) | P4, P5 | 2026-12-04T10:07:50+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 14.183 秒 |
| compare | ja | Compare | [compare.gif](ja/compare.gif), [compare.png](ja/compare.png) | P4, P5 | 2026-12-04T10:08:32+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 15.700 秒 |
| connect | en | Connect to any eLabFTW server | [connect.gif](en/connect.gif), [connect.png](en/connect.png) | なし | 2026-12-04T10:09:16+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.037 秒 |
| connect | ja | Connect to any eLabFTW server | [connect.gif](ja/connect.gif), [connect.png](ja/connect.png) | なし | 2026-12-04T10:09:45+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.053 秒 |
| critique | en | Critique | [critique.gif](en/critique.gif), [critique.png](en/critique.png) | P3, P7 | 2026-12-04T10:10:13+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 24.308 秒 |
| critique | ja | Critique | [critique.gif](ja/critique.gif), [critique.png](ja/critique.png) | P3, P7 | 2026-12-04T10:11:08+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 14.813 秒 |
| crop | en | Crop | [crop.gif](en/crop.gif), [crop.png](en/crop.png) | P3 | 2026-12-04T10:11:53+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.312 秒 |
| crop | ja | Crop | [crop.gif](ja/crop.gif), [crop.png](ja/crop.png) | P3 | 2026-12-04T10:12:19+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.348 秒 |
| experiments | en | Experiment list | [experiments.gif](en/experiments.gif), [experiments.png](en/experiments.png) | なし | 2026-12-04T10:12:48+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.133 秒 |
| experiments | ja | Experiment list | [experiments.gif](ja/experiments.gif), [experiments.png](ja/experiments.png) | なし | 2026-12-04T10:13:30+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.081 秒 |
| extras-addons | en | Addons | [extras-addons.gif](en/extras-addons.gif), [extras-addons.png](en/extras-addons.png) | なし | 2026-12-04T10:14:10+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.067 秒 |
| extras-addons | ja | Addons | [extras-addons.gif](ja/extras-addons.gif), [extras-addons.png](ja/extras-addons.png) | なし | 2026-12-04T10:14:33+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.100 秒 |
| extras-lang | en | English/Japanese UI toggle | [extras-lang.gif](en/extras-lang.gif), [extras-lang.png](en/extras-lang.png) | なし | 2026-12-04T10:14:58+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.082 秒 |
| extras-lang | ja | English/Japanese UI toggle | [extras-lang.gif](ja/extras-lang.gif), [extras-lang.png](ja/extras-lang.png) | なし | 2026-12-04T10:15:21+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.093 秒 |
| extras-theme | en | Color theming | [extras-theme.gif](en/extras-theme.gif), [extras-theme.png](en/extras-theme.png) | なし | 2026-12-04T10:15:44+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.122 秒 |
| extras-theme | ja | Color theming | [extras-theme.gif](ja/extras-theme.gif), [extras-theme.png](ja/extras-theme.png) | なし | 2026-12-04T10:16:08+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.073 秒 |
| lazy-load | en | Fast on image-heavy notes | [lazy-load.gif](en/lazy-load.gif) | P3, P4, P5, P6, P7 | 2026-12-04T10:16:33+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.307 秒 |
| lazy-load | ja | Fast on image-heavy notes | [lazy-load.gif](ja/lazy-load.gif) | P3, P4, P5, P6, P7 | 2026-12-04T10:17:06+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.322 秒 |
| manage-users | en | Manage Users | [manage-users.gif](en/manage-users.gif), [manage-users.png](en/manage-users.png) | なし | 2026-12-04T10:17:39+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.046 秒 |
| manage-users | ja | Manage Users | [manage-users.gif](ja/manage-users.gif), [manage-users.png](ja/manage-users.png) | なし | 2026-12-04T10:18:06+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.061 秒 |
| ocr | en | OCR to experiment | [ocr.gif](en/ocr.gif), [ocr.png](en/ocr.png) | P1 | 2026-12-04T10:18:32+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 19.897 秒 |
| ocr | ja | OCR to experiment | [ocr.gif](ja/ocr.gif), [ocr.png](ja/ocr.png) | P1J | 2026-12-04T10:19:18+09:00 | 1.0.0 / tree 29861f9bab1b | gemma3:12b | 19.789 秒 |
| placement | en | In-body placement | [placement.gif](en/placement.gif), [placement.png](en/placement.png) | なし | 2026-12-04T10:20:06+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.284 秒 |
| placement | ja | In-body placement | [placement.gif](ja/placement.gif), [placement.png](ja/placement.png) | なし | 2026-12-04T10:20:37+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.325 秒 |
| select-reorder | en | Select and reorder | [select-reorder.gif](en/select-reorder.gif), [select-reorder.png](en/select-reorder.png) | P1, P3, P4 | 2026-12-04T10:21:08+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.304 秒 |
| select-reorder | ja | Select and reorder | [select-reorder.gif](ja/select-reorder.gif), [select-reorder.png](ja/select-reorder.png) | P1J, P3, P4 | 2026-12-04T10:21:35+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.417 秒 |
| take-photo | en | Take a photo | [take-photo.gif](en/take-photo.gif), [take-photo.png](en/take-photo.png) | P3 | 2026-12-04T10:21:59+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.318 秒 |
| take-photo | ja | Take a photo | [take-photo.gif](ja/take-photo.gif), [take-photo.png](ja/take-photo.png) | P3 | 2026-12-04T10:22:23+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.359 秒 |
| upload | en | Image capture and upload | [upload.gif](en/upload.gif), [upload.png](en/upload.png) | P1, P3 | 2026-12-04T10:22:47+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.303 秒 |
| upload | ja | Image capture and upload | [upload.gif](ja/upload.gif), [upload.png](ja/upload.png) | P1J, P3 | 2026-12-04T10:23:17+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.312 秒 |
| upload-elabftw | en | eLabFTW uploaded images | [upload-elabftw.png](en/upload-elabftw.png) | P1, P3 | 2026-12-04T10:22:47+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.000 秒 |
| upload-elabftw | ja | eLabFTW uploaded images | [upload-elabftw.png](ja/upload-elabftw.png) | P1J, P3 | 2026-12-04T10:23:17+09:00 | 1.0.0 / tree 29861f9bab1b | 未使用 | 0.000 秒 |

「アプリの版」は `/health` の version と、追跡済みアプリ部分だけの Git tree（先頭 12 桁）です。
撮影前に `python3 demo/stale-ids.py` を実行すると、HEAD との差分と、画面が変わった可能性がある id・撮り直しコマンドが出ます。
完全な tree は `python3 demo/app_tree.py` で取得でき、`git diff --stat <旧tree> <新tree>` で比較できます。

<!-- capture-environment -->

撮影環境の記録: [capture-env.json](capture-env.json)。

| 項目 | 版 |
| --- | --- |
| base_image | mcr.microsoft.com/playwright/python:v1.65.2-noble |
| playwright | 1.65.2 |
| chromium | 159.0.8154.6 |
| fonts-noto-core | 20201225-2 |
| fonts-noto-cjk | 1:20230817+repack1-3 |
| fonts-noto-color-emoji | 2.047-0ubuntu0.24.04.1 |
| ffmpeg | 7:6.1.1-3ubuntu5 |
| elabftw | 6.1.0 |
| changed_at | 2026-12-01T09:43:27+00:00 |

> 撮影環境が変わりました（changed_at: 2026-12-01T09:43:27+00:00）。今回の対象外の id・言語は古い環境のままです。

<!-- /capture-environment -->
