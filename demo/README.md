# BenchLens デモ撮影

基準は [SPEC.md](SPEC.md)。ノートは各言語 1 ページ、言語は 2 通りです。
模写文は SPEC 6 節どおりの全 11 行を使います。末尾の「Next: NMR for composition.」/「次: NMR で組成を確認」も含めます。
英語の画面は P1、日本語の画面は P1J とその書き起こしを使います。
写真は **7 枚**（P1・P1J・P3〜P7）です。P3〜P7 は両言語で共通です。
登録済みの台本は `connect`、`experiments`、
`accounts`、`accounts-delete`、`choose-llm`、`manage-users`、`extras-addons`、`extras-theme`、`extras-lang`、
`placement`（各 en / ja）です。段階 A で写真の生成・検証・取り込みと preview の分離を追加しました。
段階 B で写真を使う13台本（各 en / ja）も登録しました。新しい台本は Docker での撮影確認が必要です。
従来の 16 組（8 台本 × 2 言語）は Docker で撮影済みで、
`demo/out/capture-report.json` に全組の成功記録があります。
experiments のカテゴリー絞り込みとカードの名前表示は、2026-12-01 に
benchlens-ui-fixes で修正されました。seed と台本にカテゴリーを追加しました。
既存素材には未反映で、6.1.0 での撮り直し時に実画面を確認します。

ホストには追加ビルドコンテキスト対応の Docker Compose v2（2.17 以降）、Python 3.10 以降、git、ffmpeg / ffprobe が必要です。
ホストの Python に撮影用パッケージを追加する必要はありません。
この worktree のルートで実行します。

```bash
# 撮影前に古い素材と対象 id を確認（Docker 不要）
python3 demo/stale-ids.py

# 全台本 × 英語・日本語
./demo/make-media.sh

# 個別に撮り直す
./demo/make-media.sh --ids connect --langs en
./demo/make-media.sh --ids placement --langs ja

# Docker を起動せず登録と組み合わせを確認する
python3 demo/capture/run.py --list
python3 demo/capture/run.py --matrix
```

`make-media.sh` は各 (id, 言語) の直前に `seed.sh <en|ja>` →
`reset-app.sh` → 撮影を実行します。eLabFTW の `db:populate` は毎回デモ DB を
作り直します。日本語では題名が「デモ実験 1〜4」、見出しが「手順」「結果」、
表の項目名も日本語になります。カテゴリーは英語 Synthesis・Measurement、日本語 合成・測定です。タグ・利用者名・数値は共通です。
実験 1 は表と TinyMCE 形式の折りたたみを含みます。eLabFTW のサニタイザが
`div` のクラスを落とすため、`<details class="mce-accordion"><summary>…</summary>`
の直下に子要素が並ぶ形です（`seed/render.py`）。実験 1・2 は Demo User、
3・4 は Demo User B（demo-b@example.org）の所有です。
タグは 1・3 が demo、2・4 が sample の各 1 個です。カテゴリーは 1・3 が Synthesis / 合成、2・4 が Measurement / 測定です。
seed は撮影 id を受け取らず、同じ言語なら全 id で同じデータを作ります。
2 人目のパスワード用の内部変数名 `DEMO_SAMPLE_PASSWORD` はそのまま使います。
`seed/fix-owners.sql` は populate 完了後に所有者を固定し、その後、題名の番号 N ごとに
`modified_at = '2026-01-0N 12:00:00'` を明示的に SET します（日英共通）。
所有者の UPDATE に伴う自動更新時刻を上書きし、一覧 API の降順を **4,3,2,1** に固定します。
seed 内ではこの SQL の後に experiments を更新する処理はなく、読み取りの検証だけです。
`seed/verify.py <en|ja>` は API の一覧（`experiments?limit=100`）の題名末尾の番号が
4,3,2,1 の順であることと、題名・所有者・タグ・カテゴリー・本文の言語・折りたたみを検証します。
experiments の撮影は所有者・タグ・カテゴリーの絞り込みを対象とし、一覧の変化とカードのカテゴリー名を検査します。

BenchLens の app-data と LLM のログイン用ボリュームも撮影ごとに初期化します。
空の DB では `demo-admin` を最初に API で登録します。既定の承認設定のまま、
通常の撮影に使う `demo` は管理者が API で承認します。connect は録画中にログインし、
accounts-delete は未接続の通常利用者として撮ります。accounts はログインせずに録画中に登録し、
管理者の承認を待つ画面まで撮ります。パスワードには既存の 16 文字のデモ用乱数を使います。
manage-users は管理者で開き、保留の `demo` を承認し、`demo2` を作成します。
作成は実際の操作で、画面に出る 1 回限りの合言葉だけを描画前に固定ダミー
`DEMO-ONLY-NOT-A-PASSPHRASE` に置き換えます。この文字列はログインに使えません。
デモ用のアカウント以外のデータは使いません。
表示言語はページを作る前にアプリの `localStorage.app_lang` に設定します。
extras-lang だけは録画中に反対の言語へ切り替え、PNG も切替後を保存します。

placement は画像選択なしで編集画面を開けます。ブロック間・表のセル・折りたたみ内に
計 3 か所へ、順に `[image01]`、`Check` / `確認`、`[image02]` を置き、まとめて保存します。
3 か所の挿入では `helpers.tap(..., hold_ms=700)` で印を見せてから押します
（共通の 100ms と合わせて押す前に約 800ms）。台本の進み方を遅くして追いやすくし、
保存は通常のタップとし、全体は 8〜9 秒、GIF は 1,900,000 バイト未満を目標にします。GIF を 3fps 固定にはしません。
placement は写真を読み込みません。extras-addons は AI 無効時にも使える
外観パネルをオフ・オンにします。extras-theme は Ocean → Sunset と色だけを変えます。
Linux の fontconfig では Noto 以外を除外し、Noto Sans / Serif / CJK /
Symbols / Color Emoji を使います。sans-serif と system-ui の優先順は
Noto Sans → Noto Sans CJK JP → Noto Color Emoji → Noto Sans Symbols2 → Noto Sans Symbols です。
絵文字はカラーを優先し、Color Emoji にない ▸ ▾ は Symbols2 などで描きます。
BenchLens の台本の最終場面で CDP の
`CSS.getPlatformFontsForNode` を全要素に実行し、実際の familyName に `Noto` を
含まないものがあれば、その family 名を出して撮影を失敗させます。
成功時の family 名は `capture-report.json` の `font_families` に記録します。

`up.sh` は初回生成の `demo/.data/env` を再利用します（権限 600）。
`populate.yml` も同ディレクトリに生成し、stdin 経由でコンテナの `/run` tmpfs に
渡して実行後に消します。秘密の値・ファイルを共有しないでください。

## 出力と docs への差し込み

- GIF・PNG: `docs/media/{en,ja}/<id>.{gif,png}`
- MP4: `demo/out/{en,ja}/<id>.mp4`（Git 対象外）
- 中間 WebM・PNG: `demo/out/<lang>/<id>/`（WebM は再撮影で増えます）
- 結果: `demo/out/capture-report.json`。失敗時は `status` / `phase` を確認します。
- 素材一覧: `docs/media/MEDIA.md`。`run.py` が既存の表に成功した (id, 言語) の行を併合します。他の行は残し、id・言語順に並べます。

PNG は 780×1688、動画は 390×844、GIF は幅 390 のまま、音声なし。
例外は api-key の動画・PNG と upload-elabftw.png で、実測したヘッダの帯を切り落とした高さです。
字幕は SPEC が認める待ち時間省略・低速通信・eLabFTW の画面の表示だけです。省略後の動画が 5〜20 秒を外れるか、GIF が 2,000,000 バイトを
超える場合は失敗します。変換は 10fps・256 色ディザから始め、10fps・128 色・ディザなし、
10fps・64 色・ディザなし、続いて 64 色のまま 8→6→5→4fps の順に試します。
幅 390 と `capture/export.py` の段階は維持し、placement が容量を超える場合は台本の待ちの配分で調整します。
過去の成功ファイルは失敗しても残るため、report が `ok` の組み合わせだけ採用してください。

撮影後のフレーム検査とデモ以外のコンテナ確認が通ると、ホストで
`capture/insert_media.py` が実在する GIF・PNG のリンクを README と docs の該当節に追加します。
既存の本文は変更せず、同じリンクは重複させません。英日とも `choose-llm` は settings の
アドオン節、`accounts` と `manage-users` は利用者の登録と管理の節です。
比較の画像は既存の位置で更新します。
撮影を完了していない組み合わせのリンクは追加しません。

## アプリの版と撮影環境の検査

撮影前に `python3 demo/stale-ids.py` を実行します。MEDIA.md の各行の tree と
HEAD のアプリ部分を比較し、変更ファイル・画面が変わった可能性がある id と
`./demo/make-media.sh --ids ...` を表示します。変更がなければ「撮り直し不要」です。
components の対応表は `stale-ids.py` の `SCREENS`（各台本が通る画面）です。
LanguageToggle は全画面、Dashboard は接続・一覧・各 Extras・配置、Auth は
アカウント・削除・接続、AddonsPage / ThemeAddon はアドオン・テーマが対象です。
Uploader とその子パネル（BodyPlacer、ImageCompare など）は配置を対象に含めます。
未知の component / 台本と、components 以外の変更は全 id を対象にする保守的な判定です。
旧 tree が消えている・版が読めない場合も理由を出して全 id を対象にします。
台本を追加・変更したらこの対応表も見直してください。

`python3 demo/app_tree.py` はアプリ部分に未コミット変更があるとファイル名を出し、
終了コード 1 になります。対象は frontend/、トップ直下の `:(glob)*.py`、
Dockerfile、requirements.txt（未追跡も検査、ignore 済みは除外）です。
docs/・demo/ の変更では止まりません。変更がなければ HEAD の追跡済み部分から
本物の Git tree を作り、完全なハッシュを出します。一時 index を使うので通常の
index は変えません。ls-tree は glob magic 非対応のため、HEAD の直下から .py 名を
解決して ls-tree → update-index --index-info → write-tree に渡します。
`git diff --stat <旧tree> <新tree>` で差分を確認できます。
MEDIA.md の版はコンテナ内から取得する `/health` の version と tree 先頭 12 桁の
`1.0.0 / tree 0123456789ab` 形式です。撮影日は撮り直した行だけを更新します。

撮影では app_tree 検査を Docker 操作より前に行い、capture ビルド後・seed 前に
`capture/envinfo.py` をコンテナで 1 回実行します。Playwright、Chromium、Noto 3 パッケージ、
ffmpeg の実際の版と、イメージにコピーした Dockerfile の FROM タグを比較します。
さらに `capture_env.py` がデモの elabftw-demo コンテナの作成時イメージタグから
eLabFTW の版を取得し、環境 JSON の `elabftw` と MEDIA.md の撮影環境表に記録します。
取得できない時や版を示すタグがない時は「不明」とし、compose の設定値から推測しません。
既存の撮影記録には後付けせず、次回撮影時に記録します。
記録は Git 管理対象の `docs/media/capture-env.json`、要点は MEDIA.md の表、
各撮影の版は capture-report.json の `capture_environment` にも残ります。
基準 JSON がなければ初回として進み、指定した全撮影と本番コンテナ確認が成功した後に保存します。
不一致は項目ごとに表示して停止します。環境変更を採用する時だけ次を実行します。

```bash
./demo/make-media.sh --allow-env-change --ids placement --langs en,ja
```

成功後に JSON と MEDIA.md の環境表を更新します。部分撮影で環境が変わった場合は、
`changed_at`（UTC）と「対象外の id・言語は古い環境のまま」の注記を残します。
一度残した注記は部分撮影では保持し、全行を撮り直した時に消します。
失敗した撮影でも先に成功した素材の行は更新されますが、環境の基準 JSON は更新しません。

```bash
# capture イメージはビルド済み、demo/.data/env は作成済みが前提
./demo/make-media.sh --check
```

`--check` はアプリの未コミット検査と、既存 capture イメージでの envinfo・環境比較だけを
行います。ビルド・pull・seed・撮影・基準 JSON の更新は行いません。
終了コードは一致（または基準未作成）で 0、アプリ変更・環境不一致などの失敗で 1、
capture イメージがなければ理由を出して 2 です。`--allow-env-change` を併用しても
`--check` の不一致は失敗になります。未知の引数は従来どおり argparse が拒否します。

初期 JSON を撮影せずに作る場合は、現在の capture イメージで envinfo を直接実行します。
新しいビルドは Dockerfile の FROM をイメージ内にも保持します。既存イメージでは
マウントした capture/Dockerfile の FROM を読みます（基準作成前に FROM を変えないでください）。
バージョン値は手で推定しません。

```bash
# demo/.data/env とビルド済み capture イメージを使う。撮影はしない。
# 一時ファイル経由にし、envinfo 失敗で基準ファイルを空にしない。
(
    set -e
    source demo/common.sh
    require_env
    mkdir -p "$DEMO_DIR/out"
    env_json="$(mktemp "$DEMO_DIR/out/envinfo.XXXXXX")"
    trap 'rm -f -- "$env_json"' EXIT
    compose run --rm --no-deps --pull never --entrypoint python capture /capture/envinfo.py > "$env_json"
    mv "$env_json" "$REPO_DIR/docs/media/capture-env.json"
)
```

直接出力には changed_at と elabftw はありません（eLabFTW の観測なしとして扱います）。
通常の撮影では compare が実コンテナから版を取得し、撮影成功後に基準へ反映します。
MEDIA.md の環境表は次の撮影成功時に自動更新されます。

## id ごとの撮り直しとデバッグ

SPEC 8 節に従い、変更した id と言語だけを指定します。例えば:

```bash
./demo/make-media.sh --ids experiments,placement,accounts-delete --langs en,ja
```

対象ごとにデモデータとアプリを初期化し、成功した素材だけを置き換えます。
`MEDIA.md` は該当行だけ更新・追加され、他の行は消えません。
古い capture-report がない新しい checkout でも既存の表を引き継ぎます。
フォント設定・GIF エンコーダーを変更した時は、全 id の撮り直しが必要です。
Docker イメージを作り直す手順も `make-media.sh` の `up.sh` に含まれます。

エラーの詳細が必要な時だけ、ローカルで次を使います。

```bash
DEMO_DEBUG=1 ./demo/make-media.sh --ids placement --langs ja
```

`DEMO_DEBUG=1` は撮影コンテナへ渡され、例外の traceback を出します。
出力には入力した値（デモ用のパスワード・API キーを含む）が含まれうるため、
公開・共有しないでください。通常は例外の種類と失敗 phase だけを表示します
（Noto 違反の family 名とエンコード検証の理由は表示します）。

## 撮影記録と再撮影時の確認

既存の成功記録では全 16 組が幅 390・2,000,000 バイト以下の GIF に書き出されています。
experiments はカテゴリー絞り込みなしで、placement は 3 か所の配置を撮影しています。
accounts-delete は日英とも 8.76 秒です。撮影日時・容量・使用 fps は
`demo/out/capture-report.json`、素材の一覧は `docs/media/MEDIA.md` を参照してください。

再撮影では、撮影記録と実際の出力を使って次を確認します。

- Noto による記号 ▸ ▾ → × とカラー絵文字の描画、および全 16 組の CDP 検査。
- seed の日英の一覧 API が 4,3,2,1 の順であること。experiments の撮影が「全員 4 件（4,3,2,1）→ 自分 2 件（2,1）→ 全員 4 件 → sample 2 件（4,2）→ 全員 4 件 → Synthesis / 合成 2 件（3,1）→ Measurement / 測定 2 件（4,2）」となること。
- placement のブロック間の `[image01]`、表セルのメモ、折りたたみ内の `[image02]` の保存。印が押す前に見え、全体 8〜9 秒、保存前の PNG に配置印が見え、GIF が 1,900,000 バイト未満であること。
- accounts-delete の 2 回の削除で押す前の印が見え、最後のログイン画面が約 1.5 秒見えること。
- 全 GIF が幅 390・2,000,000 バイト以下、PNG が 780×1688、動画が 390×844・5〜20 秒であること。
- 1 本だけの撮り直しで MEDIA.md の他の行が保たれること。タップ印・画質・最終場面と全フレームの禁止語 OCR・目視検査（SPEC 3 節の例外に注意）。

公開前の既存アプリ試験・ビルドと SPEC の合格判定は別途実施してください。

## アプリを変更した後

- 起動設定や依存の変更後は、固定したコミットでイメージを作れるか確認します。
- 認証や LLM の変更後は、`accounts,accounts-delete,choose-llm,manage-users` を日英で先に撮ります。
  承認待ち、通常利用者の削除、未ログイン表示、ダミー合言葉を確認します。
- AI の表示変更後は、保存結果の印と GIF の切れ目を目視し、全フレーム検査の結果を確認します。

## 台本を追加する

`capture/scripts/<id>.py` に `def run(page, lang, ctx)` と `FEATURE` を置くと自動登録されます。
タップは `helpers.tap`、選択は `helpers.choose`、入力は `ctx.type` を使います。
入力文は SPEC 4 節の許可済み文字列を `strings.py`、ノート由来の文を選択された `notes.json` から読みます。
placement の短いメモは同じ許可済み値を `fill` で一括入力し、フォーカスタップと文字ごとの待ちを減らします。
秘密は `ctx.secret(..., "password" / "api_key")` で既存の password 欄にだけ入力します。
乱数パスワード自体は `demo/.data/env` のみで管理し、ソースには書きません。
台本は最終場面で戻り、共通処理が PNG・動画を保存します。
新規 id の docs 対応は `insert_media.py` に追加してください。
写真・AI の台本には、本人の写真と承認済みの文、出所と実際のモデル名の記録が必要です。

## 分離と掃除

Compose の project 名は常に `benchlens-demo`。ホストのポート公開・external 接続はありません。
`make-media.sh` は稼働コンテナの ID・起動時刻を読み取り、デモ以外に変化があれば失敗します。
記録は Git 対象外の `demo/out/prod-check-before.txt` / `prod-check-after.txt` です。
本番のネットワーク・ボリューム・データは参照しません。
撮影ごとの `reset-app.sh` が削除するのは専用プロジェクトの BenchLens のデータと LLM のログイン用ボリュームです。
下記の環境全体の掃除では、専用プロジェクトの DB を含むボリュームも削除します。
**作業フォルダ直下で `-f` なしの `docker compose` を実行しないでください。**
`.dockerignore` でデモの秘密・出力をアプリの build context から除外しています。

環境の掃除は、リポジトリルートから次のコマンドだけを使います。

```bash
docker compose -p benchlens-demo -f demo/docker-compose.yml --env-file demo/.data/env down -v
```

このコマンドは `demo/.data/` と `demo/out/` のローカル記録を残します。
push・commit・公開候補への反映は行いません。

## 固定ボタンの重なりと撮影時間

`helpers.assert_clear_of_fixed` 自体は待ちを追加しません。台本の既存の表示時間を
使って固定バーの 250ms の遷移を待ち、PNG 直前は `ctx.shot` の 350ms で一度だけ
待って検査します。placement と experiments は `scroll_scene(..., settle_ms=0)` とし、
後続の PNG 撮影・結果を見せる待ちで遷移を待ちます。
experiments は 5〜20 秒、GIF は 2,000,000 バイト以下が目標です。
保存済みの英語 14.64 秒は検査追加後、日本語 10.60 秒は追加前の撮影であり、
言語による待ちの分岐はありません。追加されたスクロール待ちと検査待ちの重複を除きました。

Back / 戻ると新しいプロファイル追加の見出しの重なりは、2026-12-01 に
benchlens-ui-fixes で修正されました。`assert_clear_of_fixed` は Back / 戻るも
他の文字・コントロールと同じく重なりを失敗にします。connect は新しいプロファイルの
追加へ進む前に一覧の見出し・Logout、追加画面では見出しを含む全描画要素を検査します。
追加画面自体のボタンは Cancel / キャンセルと Add Profile / プロファイルを追加で、
Back・Logout はありません。Back のある作成・編集画面も共通の検査で失敗にします。
カテゴリー追加後の時間・容量と日英の実画面は、6.1.0 での再撮影で確認が必要です。

## 仮の写真・preview・本物への差し替え（段階 A）

7 枚（P1・P1J・P3〜P7）の JPEG の生成・作り直しと動作確認は次の手順で行います。
画像は Noto だけで描く図です。本物の写真の代わりに公開素材へ入れません。
アプリ本体・依存パッケージの変更はありません。

### 仮の写真の作り直し

`demo/.data/env` とビルド済み capture イメージが必要です（初回は `./demo/up.sh`）。

```bash
./demo/make-placeholders.sh
```

`demo/placeholders/make_placeholders.py` が Linux Chromium で SVG を PNG に描き、
ffmpeg の `-map_metadata -1` で 1536×2048 の JPEG にします（品質は q:v=4、80 前後の目安）。
各 400,000 バイトを超えたら失敗します。乱数は固定種で、生成時にも CDP で実際のフォントを検査し、
Noto 以外なら失敗します。P1・P1J の描画と notes の生成元は `capture/strings.py` の模写用の文です。
生成後の 7 枚の JPEG（P1J.jpg を含む）は Git 対象です。その後、同じコンテナで
`photo_import.py placeholder-hashes` を実行し、標準出力から `demo/placeholders/sha256.json`
（各 P の `original` と `imported`）を更新します。このサブコマンドは写真も JSON も書きません。
`imported` は取り込みと同じ sanitize 処理後の SHA-256 です。
続いてホストで `python3 demo/capture/make_notes.py --placeholders` がその `imported` を読み、
`demo/placeholders/notes.json` を作ります。`make-placeholders.sh` がこの一連の処理を行います。
ハッシュを推定して埋めず、同じ capture イメージで生成してください。
再現性は同じ capture イメージで 2 回生成して確認します。

```bash
mkdir -p demo/out
./demo/make-placeholders.sh
shasum -a 256 demo/placeholders/P*.jpg > demo/out/placeholders-first.sha256
./demo/make-placeholders.sh
shasum -a 256 demo/placeholders/P*.jpg > demo/out/placeholders-second.sha256
diff -u demo/out/placeholders-first.sha256 demo/out/placeholders-second.sha256
```

### 出所と preview の扱い

台本は `ctx.note_photo("P1")` で言語に応じた名前を選び、
`ctx.photo(...)` で写真を解決します。英語は P1、日本語は P1J が対象です。
その言語の 1 枚が `.clean.json` と SHA-256 一致なら本物の notes、
無ければ同じ言語の 1 枚を仮の写真にして仮の notes を使います。
P3〜P7 は個別に、無い写真を `/placeholders/` にフォールバックします。
使用する写真やその言語のノート写真が記録と一致しなければ停止します。
反対の言語のノート写真・notes の不一致では停止しません。
通常の capture では両フォルダを読み取り専用でマウントします。

仮の写真を 1 枚でも使った GIF・PNG・MP4 は `demo/out/preview/<lang>/<id>.*` に保存します。
`docs/media` にコピーせず、README・docs・MEDIA.md と撮影環境の基準も preview だけでは更新しません。
ホスト側の差し込みも成功 report がない場合、preview の場合、placeholder を含む場合に終了コード 1 で拒否します。
古い公開素材は残るので、直近の `capture-report.json` の `status`・`preview`・`photos` を確認してください。
混在した撮影では公開できる組だけ環境の更新対象にします。

### 本物の写真の取り込み

1. 元写真を **`demo/photos-inbox/`** に置きます（無ければ作成）。P1・P1J・P3〜P7、拡張子は
   HEIC/JPG/JPEG、番号・拡張子とも大文字小文字どちらも可（例: `p1j.HEIC`）。同じ番号は 1 枚にします。inbox 全体は Git 対象外です。
2. `./demo/swap-photos.sh` を実行します。取り込み後、notes が無い・不正・写真の SHA-256 と
   一致しない場合は両言語の不一致を表示し、全体の撮影に進まず、**取り込み済み**と表示して終了コード **3** で止まります。
3. リーダーが取り込み後の P1 と P1J を読んで書き起こし、本人に見せて了承を得た後、
   `demo/photos/notes.json` を作成・更新します。取り込みの道具は本物の notes を作りません。
4. もう一度 `./demo/swap-photos.sh` を実行します。inbox が空で取り込み済みの 7 枚が
   `.clean.json` と一致すれば取り込みを自動で飛ばし、notes の検査と写真 id の英日撮影・差し込みへ進みます。

1 コマンドで撮り直しまで済むのは notes.json が現在の写真と合っている時です。
`demo/photos/` に置いてよいのは `P1.jpg`・`P1J.jpg`・`P3.jpg`〜`P7.jpg`（小文字 `.jpg`）、`.clean.json`、
`notes.json`、`README.md` だけです。それ以外は一覧を表示し、変更せず終了コード 1 で止めます。
仮の写真は元ファイルと sanitize 後の両方の SHA-256 で照合し、正規写真へ書く前に拒否します。
初回取り込み前に `./demo/make-placeholders.sh` で仮写真のハッシュを生成してください。
現在 photos にある未取り込みの元写真や許可外の名前で check が止まるのは正常です。
今回の変更作業では元写真を開く・移す・取り込むことはしていません。

`demo/photos/notes.json.template`（以下の README 内テンプレート。実際の保存先は
`demo/photos/notes.json`）。テンプレートファイル自体は photos に置かず、
以下をコピーして実際の写真を読んだ値に置き換えます。
SHA-256 は `python3 demo/capture/photo_import.py verify` の検査後、`.clean.json` の値を使います。
`lines` は各言語の 1 ページ全 11 行の正確な書き起こしです。
`lines` の検証は 5 行以上・全行が空でないことを条件とし、行数を固定しません。
`date` は `lines` の先頭行の日付を `-` 区切りに正規化します（`2026/12/01` → `2026-12-01`）。
notes.json は **P1・P1J の 2 キー**です。
P1 と P1J の `date`・`title`・`sample_name` は各言語のノートの値、`question.en/ja` は
本人に確認する AI への質問です。両キーとも全項目が必須です。
日本語の模写文では P1J の題名は「X/Y ポリマーの析出」、日付は `2026-12-01`、
試料名は `XY-50` です。

```json
{
  "P1": {
    "sha256": "<取り込み後 P1.jpg の sha256>",
    "lines": [
      "2026-12-01   Precipitation of X/Y polymers",
      "Samples: Homo-X, Homo-Y, XY-50 (copolymer, X:Y = 50:50)",
      "Each 0.5 g in THF 5 mL",
      "Drop into methanol 50 mL, stirring",
      "Filter, dry in vacuum at 40 °C, 12 h",
      "2026-12-02",
      "Result",
      "Homo-X: white fine powder, small flakes, 0.46 g",
      "Homo-Y: white powder, large flat chunks, 0.44 g",
      "XY-50: few small flakes, 0.41 g",
      "Next: NMR for composition."
    ],
    "date": "2026-12-01",
    "title": "Precipitation of X/Y polymers",
    "sample_name": "XY-50",
    "question": {
      "en": "What is written on this label?",
      "ja": "このラベルには何と書いてありますか?"
    }
  },
  "P1J": {
    "sha256": "<取り込み後 P1J.jpg の sha256>",
    "lines": [
      "2026/12/01   X/Y ポリマーの析出",
      "試料: Homo-X、Homo-Y、XY-50(コポリマー、X:Y = 50:50)",
      "各 0.5 g を THF 5 mL に溶解",
      "メタノール 50 mL に撹拌しながら滴下",
      "ろ過し、40 °C で 12 時間真空乾燥",
      "2026/12/02",
      "結果",
      "Homo-X: 白色の細かい粉末、小さな薄片、0.46 g",
      "Homo-Y: 白色の粉末、大きな平たい塊、0.44 g",
      "XY-50: 小さな薄片が少量、0.41 g",
      "次: NMR で組成を確認"
    ],
    "date": "2026-12-01",
    "title": "X/Y ポリマーの析出",
    "sample_name": "XY-50",
    "question": {
      "en": "What is written on this label?",
      "ja": "このラベルには何と書いてありますか?"
    }
  }
}
```

その言語の本物の 1 枚（en: P1、ja: P1J）がそろった場合、撮影・seed は本物の notes のみを読みます。
それ以外は仮の notes を読み、写真台本は preview へ出します。
notes が無い・形が不正なら停止し、strings.py の模写文へは戻しません。
本物の SHA-256 不一致はホストの `make-media.sh` が選択された言語について Docker 操作前に拒否し、
コンテナ内でも notes を読む時にもう一度拒否します。実験 2 の seed 本文も同じ選択規則です。

### 1 枚だけの差し替えと失敗後の再開

例えば P3 だけ替える時は、inbox に P3 だけ置いて `./demo/swap-photos.sh` を実行します。
取り込み済みの P*.jpg を消す必要はありません。残りは `.clean.json` と一致すればそのまま使い、
再圧縮しません。inbox にも取り込み済みにも無い番号は一覧を表示して終了コード 1 で止めます。
P1 または P1J を替えた場合は、取り込み後の写真に合わせて上の書き起こし・了承をやり直します。

元写真は `demo/.data/photo-originals/` に時刻付き・上書き禁止で残ります（Git 対象外）。
HEIC は元形式を照合後、ホストの macOS 標準 `sips` で JPEG に変換します。
コンテナの Chromium canvas で EXIF の向きを反映し、長辺最大 2048・品質 85 の JPEG にします。
APP1（Exif/XMP）・Exif/GPS を検査し、全差し替え分が合格してから正規 JPEG と `.clean.json` を更新します。

- notes の検査や撮影で失敗した場合: 写真の取り込みは済んでいるので、原因を直して同じコマンドを実行します。
- 取り込み途中で失敗した場合: 退避先の必要な元写真を **コピーして** inbox に P番号＋元拡張子で戻し、
  同じコマンドを実行します。同じ番号を重複させず、既に inbox に残る元写真も確認してください。
  仮写真拒否の場合は本人の写真に置き換えます。
- ステージング `demo/.data/photo-input.*` は通常 EXIT trap で消えます。強制終了で残った場合は、
  実行中の取り込みが無いことと退避先の元写真を確認し、該当する一時ディレクトリだけ削除します。
  正規ファイルの置換中だけ作る `demo/photos/.import-*` が残った場合も、元写真を確認して
  該当する一時ディレクトリだけ削除し、差し替え分を inbox から再取り込みします。
  `photo-originals/` は消しません。

取り込み後のメタデータ除去・SHA-256・既知の仮写真の拒否は Docker なしでも検査できます。

```bash
python3 demo/capture/photo_import.py verify
python3 demo/capture/notes.py
```

### AI と段階 B の台本

`demo/llm-config.json` で Claude、ChatGPT、Ollama を表示します。
AI に回答するのはホストの Ollama (`gemma3:12b`) だけです。
choose-llm では既定の Ollama とモデル名を選択欄で見せ、Claude と ChatGPT の
未ログイン表示を確認します。どちらのサービスにもログインしません。
`benchlens-noai` は同じイメージを使い、LLM の設定とログイン用ボリュームを持ちません。

イメージは `INSTALL_LLM_CLI=both` で作ります。撮影前にホストの Ollama を起動し、
`ollama pull gemma3:12b` でモデルを用意してください。

撮影前にホストの `http://localhost:11434/api/generate` でモデルを一度温めます。
各撮影の直前に、録画用とは別の API セッションで
`/api/llm/choices?notices=1` を確認します。警告のない既定の Ollama と
設定どおりのモデルが利用できるまで最大 120 秒待ちます。
失敗時は最後の状態を表示して停止します。

context 全体の init script は MutationObserver で Uploader の画像選択欄と AI の
3 ボタン（日英両方）を監視します。画像ごとのキャプション欄があれば、Short / Long の
両ボタンも title 属性で検査します（生成中の `...` 表示にも対応）。
初回描画の待ちは 25fps の撮影フレームに換算し、描画・録画の時刻差を含む範囲を編集時に除きます。
撮影終了時も同じフレーム範囲で除去を確認します。確認後の欠落と、未確認のまま閉じた場合は失敗します。
欠落は `window.__demoAiMissing` に保持し、遷移・ページを閉じる前の証跡も集約します。
動画を閉じる前に context 内の全ページを検査し、欠落があれば失敗します。
`ctx.url_noai` で始まる URL のページだけが例外です。
report の各項目には `ai_enabled: true` と `ai_buttons_checked: true/false` を記録します。
後者は Uploader を実際に開き、ボタンを確認できたかを表します。
Uploader を開かない id は status の検査だけで合格できます。

Docker・Playwright 不要の検査用テスト（Python と Node の標準ライブラリのみ）:

```bash
python3 -B demo/capture/selftest_ai.py
```

HTML サンプルを本番と同じ純粋な JS 判定関数へ渡し、ボタンの有無、日英、キャプション、
AI 無効側の例外を確認します。撮影台本には追加の操作・待ち時間を入れません。
5〜20 秒・GIF 2,000,000 バイト以下の既存の export 検査も維持します。

手動でサービスを初期化する例:

```bash
./demo/reset-app.sh
# AI 有効の本体と、無効の別サービスを初期化する（ai-off 撮影用）
./demo/reset-app.sh --noai
```

`benchlens-noai` は noai profile 内で同じイメージと専用 app-data-noai を使い、ポートは公開しません。
台本から `ctx.url_noai` でアクセスできます。`run.py` が同じ BrowserContext から両 origin に `setup_session(..., url=...)` を行います。
AI 台本は応答が設定の Ollama とモデルを示すことを確認します。保存したノートとキャプションでは、その印が映る位置で撮影します。
report と MEDIA.md にモデル名と写真番号を出し、AI 素材の alt にもモデル名を加えます。
`ai-off` は `STILLS_ONLY = True` とし、`ctx.shot(page, name="disabled")` と `name="enabled"` を使います。
GIF は書き出さず 2 枚の PNG を docs に、disabled の 1 枚を README に差し込みます。
実験 2 は英語 P1、日本語 P1J の各 11 行を行ごとの `<p>` にし、
先頭行より後で最初に現れる日付だけの行（`^\d{4}[-/]\d{2}[-/]\d{2}\s*$`）より前を Procedure / 手順、その行以降を Results / 結果 の下に置き、表も残しています。
日付だけの行がない場合は失敗します。行数は固定せず、10 行・11 行のどちらも扱えます。
実験 1・3・4 の本文と一覧の題名・件数は変えていません。

Docker での確認事項: JPEG の見た目・寸法・容量・2 回生成の SHA-256、Noto 検査、
縦横の異なる EXIF 向きと HEIC の取り込み、7 枚不足時の無変更、preview の二重拒否、
real のみの公開、ai-off の 2 origin・別 DB、LLM のモデル名と 180 秒のタイムアウトです。


## 段階 B: 写真台本と共通の道具

新規台本は `capture/scripts/<id>.py` の `run(page, lang, ctx)` に書きます。
共通の画面操作は `capture/photo_scenes.py`、定型文は `capture/strings.py`、
ノート由来の入力は `ctx.text`（選択・検証済み notes）です。
写真は必ず `ctx.photo("P3")` のパスを使い、`page.expect_file_chooser()` の中で
アプリの label を `tap(..., hold_ms=...)` してから chooser に渡します。
カメラ用 input の `capture="environment"` も検査し、ヘッドレスでカメラ画面は出しません。
止まる場面では `scroll_scene` と `assert_clear_of_fixed` を使い、結果が分かる場面を `ctx.shot(page)` で撮ります。

- `ctx.wait_omitted(page)`: AI の実応答を待つ操作を `with` で包みます。3秒を超えると
  最初の1秒と最後の0.1秒を残す cut を `ctx.cuts` に追加し、待った秒数の字幕を1.6秒表示します。
  時計は録画ページ作成時の monotonic 基準です。複数回の cut は ffmpeg の trim/setpts/concat で処理し、
  MP4 と GIF を同じ切り取り済み動画から作ります。report / MEDIA.md に切り取った秒数の合計を記録します。
- `ctx.slow_network(page, latency=150, download=65536, upload=65536)`: CDP で遅延（ms）と帯域（bytes/s）を
  制限する `with` です。場面の間、低速通信の字幕を固定表示し、終了時に解除します。
  字幕は下部中央の空いた場所を測って配置し、空きがなければ重ねず失敗します。
- `STILLS_ONLY = True`: record_video を設定せず、名前付き `ctx.shot` を複数回呼べます。
  出力は `<id>-<name>.png`。report は `stills` と `files` を持ち、GIF の統計は持ちません。
- `NO_STILL = True`: PNG を撮らず、GIF と MP4 のみ出します。lazy-load が使用します。
- `ctx.use_ai()`: 環境変数のモデル名を記録します。応答は最大200秒待ちます。
  AI の HTTP エラー・空の出力・画面上のエラーは失敗にし、回答を差し替えません。
- `setup(context, lang, ctx)`（任意）: 録画ページを作る前の準備です。
  lazy-load はデモ用 eLabFTW API に P3〜P7 を繰り返して15枚添付し、Uploader と同形式の img を本文へ追記します。
  各撮影の seed がこれを消すため、別 id の本文へ残りません。

| id | 流れ・PNG の場面 |
| --- | --- |
| select-reorder | P1/P3/P4（ja は P1J/P3/P4）の 3 枚 → ◀▶で交換 → 並び替え後 |
| take-photo | 写真を撮る → P3 → 選択後 |
| crop | P3 → Square → Done → 切り取り後 |
| caption | notes の試料名 → 短文AI → 最後の1文を削除 → 修正後 |
| upload | P1/P3（ja は P1J/P3）の 2 枚 → 表示サイズ変更 → アップロード → 本文を表示 |
| lazy-load | 録画前に15枚準備 → 低速通信 → 本文 → 内部スクロール（PNGなし） |
| ask-ai | P3 → 許可された質問 → 回答のPNG → 保存 |
| ocr | P1（ja は P1J）→ 抽出 → 実プレビューと同じノートを照合して該当行を修正 → PNG → 追記 |
| compare | P4参照/P5対象 → 比較 → 結果のPNG → 保存 |
| classify | P4/P5に許可されたラベル → P6対象 → 分類結果 |
| critique | P3参照/P7対象 → 追加指示を空のまま批評 → 結果 |
| ai-output | P3 → 回答言語 → 質問 → プレビューの隙間を選択 → 選択印（保存しない） |
| ai-off | 無効URL/有効URL → 同じ実験とP3 → disabled/enabledの2PNG |

caption の短文出力が1文だけなら、1文削除後に結果を残せないため失敗します。
OCR は実際のプレビューの各行とその言語の P1 / P1J を比較し、対応する箇所を同じノートの原文で打ち直します。
タイトル・日付・本文にその言語の P1 / P1J と対応付けできない行がある出力は失敗します。構造化された試薬・条件等の表現や
大きく崩れた読み取りの正しさは実画面で確認してください。

Docker で新しい26組を撮影し、5〜20秒・2MB以下、字幕位置、固定ボタンとの非重複、
結果のPNG、OCR修正内容、AI保存、lazy-loadの画像読み込みと帯域、ai-offの2PNGと動画なしを確認します。
仮の写真の出力先は `demo/out/preview/<lang>/` のみです。
本物に差し替えた後だけ docs/media と差し込み・MEDIA.md が更新されます。


## 言語別ノートの更新確認

順序は **置く → 取り込み → 書き起こし → 撮影** です。
`swap-photos.sh` は 7 枚不足なら不足番号を表示して終了コード 1 で停止します。
両言語の notes を撮影前にすべて検査し、一方でも合わなければ言語を表示して、
写真は取り込み済みである旨とともに終了コード 3 で全体を停止します。
個別の `make-media.sh --langs ja` は ja の notes だけを検査します（en も同様）。

P1・P1J・P7 の JPEG は今回の仕様でまだ生成していません。
`placeholders/sha256.json` の P1・P1J・P7 と `placeholders/notes.json` の対応 sha256 は
再生成待ちの `null` で、有効なハッシュとしては受け付けません。
利用前に Docker で `./demo/make-placeholders.sh` を実行してください。
7 枚を Noto フォントだけで生成し、元 JPEG と sanitize 後のハッシュ、2 キーの notes を更新します。
日本語の描画は Noto Sans CJK JP、英語と同じ罫線・傾き・固定乱数の揺らぎです。
分類の参照ラベルは両言語とも Homo-X・Homo-Y、キャプションは XY-50 です。
P3 は瓶に丁寧な「XY-50 / 12/01」、P7 は同じ瓶に傾き・太さがばらつく「XY-50」だけのラベルです。
select-reorder と upload は既存の待ち時間を増やさず、5〜20 秒・GIF 2MB 以下を撮影時に検査します。

Docker 不要の言語別 notes・取り込み試験（ダミーデータ・一時ディレクトリのみ）:

```bash
python3 -B demo/capture/selftest_notes.py
python3 -B demo/capture/selftest_demo.py
python3 -B demo/capture/selftest_ai.py
python3 -B demo/capture/selftest_elab.py
```

Docker では 7 枚の生成を 2 回行って SHA-256 が同じこと、1536×2048・EXIF なし、
Noto 以外が拒否されること、日本語の字が切れずに読めることを確認してください。
P1・P1J の HEIC 取り込み、ja の選択ファイル名、OCR 修正、キャプション、
実験 2 の日本語本文（手順 / 結果）と英語版も実画面で確認します。


## 段階 S: eLabFTW の画面（api-key / upload）

`api-key` を登録しました。写真・AI 呼び出しなし、英日とも名前は `BenchLens`、
Read/Write を select で選び、生成したキーをコピーします。5〜15 秒の GIF と PNG を作ります。
全 id と同じく AI は有効のまま、撮影前の `/api/llm/status` 検査も必須です。
Uploader は開かないため `ai_buttons_checked: false` で正常です。
`insert_media.py` は成功後にだけ getting-started の API キー節へ GIF・PNG を追加します。
README_FEATURES には含めません。今回の修正では Docker 撮影と素材の更新はしていません。

`upload` の動画と upload.png は BenchLens の「本文を表示」までです。
録画ページを閉じた後、同じ context に別ページを開いて実験 2 の eLabFTW 本文を撮ります。
保存済み本文の src に一致する画像 2 枚が `complete` かつ `naturalWidth > 0` になるのを待ち、
本文へスクロールして upload-elabftw.png を保存します。このページの動画は使いません。
eLabFTW の画面という説明は静止画の alt に入り、upload 動画に字幕は出しません。
追加 PNG は docs の upload.gif / upload.png の直後に入り、README には入りません。
MEDIA.md には upload-elabftw の独立した行を作り、ファイル欄は PNG だけです。
仮の写真が含まれる場合は、追加 PNG も `demo/out/preview/<lang>/` にだけ出します。
本物の写真だけの時は `docs/media/<lang>/` に出します。

seed は Demo User（demo@example.org）の `users.lang` を en では `en_GB`、
ja では `ja_JP` に設定します。populate の既知キーの名前を `demo` に変え、
キー値は変えません。直後の既存 `seed/verify.py` が、そのキーによる API 読み取りを検証します。
利用者の言語もキー画面・警告文に反映されます。

### 自己署名 HTTPS とヘッダ・フッタの切り落とし

eLabFTW は `https://elabftw-demo:8080` で TLS を話します。compose の
`DISABLE_HTTPS=false`、`GENERATE_TLS_CERT=true` で自己署名証明書を使います。
BenchLens と benchlens-noai はデモ限定の `TLS_VERIFY=false`、撮影 context と
録画外のログイン context は `ignore_https_errors=True` です。
seed の urllib は検証なしの SSL context、lazy-load などの API 準備は
同じ撮影 context の APIRequestContext を使います。ホストのポートは公開しません。
非 root の 8080 のまま使い、443 への中継や新しいソフトは追加しません。

ログインは録画しない別 context から `/login.php` を開き、secure Cookie を撮影 context に渡します。
応答・URL・ヘッダの書き換え、meta refresh への変換、ページの CSS や DOM の変更は行いません。
追加する要素はタップの印と仕様で認めた字幕だけです。
api-key は `ALLOW_ELAB=True` で HTTPS origin への直接の移動を許可し、
その origin だけ clipboard-read / clipboard-write を付与します。
upload の動画のページには eLabFTW への移動を許可しません。

`nav#main-navbar` は sticky のまま描画します。先頭とスクロール後で
`ceil(getBoundingClientRect().bottom)` を繰り返し測り、描画中の読み取り専用監視も含めた
最大 H を使います。測定の移動は api-key の先頭 cut より前、upload は録画ページを閉じた後です。
api-key は先頭の準備コマを時間的に除いた後、全コマの上 H px を ffmpeg で空間的に切り落とし、
下端も `footer` の実測領域を使って切り落とします。`footer` がなければ最下部の
「Powered by」を含むブロックまでたどり、その中の `.fa-brands` / `.fab` / `.fa-solid` と
リンクの領域も測ります。ページ先頭・スクロール後・最後の止まりと、描画中の監視で、
可視のフッタ上端の最小値を外側へ丸め、`crop_bottom = 844 - floor(top)` の最大値 B を採用します。
フッタが画面外または非表示ならその測定値は 0 です。DOM と測定値は撮影時に読み取り、
`elab_footer_measurements` と `elab_crop_bottom` に保存します。
MP4・GIF は同じ切り取り済み動画から幅 390、高さ `844-H-B` で作ります。
静止画は 2 倍なので上 2H px、下 2B px を切り落とします。
`upload-elabftw.png` にも同じ測定・切り取り・検査を適用します。
API キーの値・コピーボタン・既存キーの表は残る領域に収まるまで本文をスクロールし、
収まらなければ撮影を失敗にします。
api-key の冒頭だけ「(eLabFTW screen)」／「(eLabFTW の画面)」を約 1.6 秒表示します。

ロゴ画像（src/class/alt 等に logo/brand を含む img）、ロゴを示す属性・文字を持つ SVG、
Brands アイコン（class の fa-brands / fab、通常・擬似要素の font-family が
Font Awesome 6 Brands）、フッタのいずれかが、切り落とし後の領域と DOM の位置で
一部でも可視で重なれば、要素の識別情報を出して失敗します。ページを変えても監視の記録を保持します。
切り落とした PNG と、MP4・GIF の毎秒 2 コマで上 6 行の平均 RGB を ffmpeg で取得し、
ナビ背景色とのユークリッド距離が 45 以下なら失敗します。これは画像内容による保守的な判定です。
H・測定値・背景色は report の `elab_crop_top` / `elab_nav_measurements` / `elab_nav_colors` に残します。
既存の api-key（英日）と upload の素材は、フッタ対応を含むこの方式で撮り直してから採用します。

### 書体・アイコンの表記

eLabFTW では静止画・最終場面の CDP `DOM.getDocument` → `DOM.querySelectorAll('*')` の
全要素に `CSS.getPlatformFontsForNode` を実行し、擬似要素も含めて実際の familyName を集めます。
許可は Noto を含む family、`Lato`、`Font Awesome 6 Free`、`Font Awesome 6 Brands`。
Material Icons を含むそれ以外があれば family 名を表示して止めます。
Brands は切り落とす領域での検出だけを許可します。`getPlatformFontsForNode` で実際に
Brands のグリフが検出されたノードは、擬似要素なら親ノードの位置と可視性を照合し、
残る領域に重なれば撮影を止めます。Font Awesome Brands のアイコン（GitHub のロゴを含む）は
フッタごと切り落として映しません。Free の他のアイコンは映るため、以下の表記は残します。
`capture-report.json` に `elab_screens: true` と `elab_font_families` を記録します。
BenchLens 側は従来の Noto 限定を維持します。

api-key と upload には eLabFTW（Deltablot SASU、AGPL-3.0）の画面が含まれます。
Lato は eLabFTW 6.0.9 と 6.1.0 で同梱を確認(6.1.0 は 2026-12-01、画面で実際に描かれた書体も撮影ごとに実測)。SIL OFL 1.1、Copyright (c) 2010-2014 Łukasz Dziedzic with Reserved Font Name Lato。
Font Awesome Free 6.4.2 by @fontawesome - https://fontawesome.com、
License https://fontawesome.com/license/free (Icons: CC BY 4.0, Fonts: SIL OFL 1.1, Code: MIT)。
eLabFTW 6.0.9 と 6.1.0 の `web/assets/main.min.css` と `fonts/OFL.txt` で確認された表記を使います(6.1.0 でも Font Awesome Free 6.4.2、Lato の著作権表記は同じ)。
`docs/media/MEDIA.md` の固定文にも記載し、成功した公開素材の実測 family を併記します。
未撮影の family は推定で埋めません。別 id の manifest 併合でも固定文と実測記録を保持します。

### 生成キーの漏れを検査する

キー値の表示を許すのは api-key のデモ生成キーだけです。他の id は伏せ字を維持します。
読んだ値は `demo/out/api-key-values.txt` に `<lang> <key>` で追記します（Git 対象外、
新規作成時の権限 600）。値を report・ログ・docs の文へ転記しません。
再撮影前のキーも監査用に残るため、このファイルを消さずに全行を照合対象にします。

Docker 撮影後、公開候補と preview の全 PNG と GIF の全フレームを文字読み取りし、
api-key 以外の id についてこの一覧の全キーと照合します。キー欄は横スクロールで
一部だけ見える場合もあるため、完全な値だけでなく 12 文字以上の連続部分も探します。
OCR 結果の空白・改行を除いた版も照合し、検出した素材は採用しません。
OCR の読み違い・見切れがありうるため、全フレームの目視検査も行います。
文字読み取り自体はこの変更では実行していません。新しいソフトも追加していません。

Docker 不要の検査:

```bash
python3 -B demo/capture/selftest_elab.py
python3 -B demo/capture/selftest_ai.py
```

Docker で確かめる対象は `./demo/make-media.sh --ids api-key,upload --langs en,ja` です。
日本語の仮ノートが未生成なら先に既存の `./demo/make-placeholders.sh` が必要です。
seed 後の既存キーの API 検証、日英の UI、録画先頭、警告・キー欄・コピー印の PNG、
両画像の本文表示、api-key の字幕と upload 動画に字幕がないこと、切り落とし後のロゴ・Brands・ヘッダ・フッタ不在と上端の色検査、書体記録、時間・容量、
キー漏れ、preview の非差し込みと api-key の getting-started だけへの差し込みを確認します。

### 最終 GIF の全コマ検査

`make-media.sh` の撮影ループ完了時に、今回 docs/media に出した GIF と
`demo/out/preview` に出した GIF だけを `demo/gate/frame_gate.py` で検査します。
間引きはせず、0 始まりの全コマを PNG に展開します。連続した同一画素のコマは
SHA-1 で OCR 結果を共有し、JSON には全コマ分を展開します。
ホストには Python 標準ライブラリと ffmpeg / ffprobe が必要です。
OCR は `mcr.microsoft.com/playwright/python:v1.65.2-noble` の使い捨てコンテナで
apt-get により Tesseract（英語・日本語）を導入して実行します。ネット接続が必要です。
Compose は使わず、ポートも公開せず、一時作業ディレクトリだけを `/w` にマウントし、
終了時に `--rm` でコンテナを削除します。一時ファイルも検査終了時に削除します。

```bash
# docs/media/en と ja の全 GIF を検査
./demo/frame-gate.sh
# 個別（--only は繰り返し指定可。preview も指定可）
./demo/frame-gate.sh --only docs/media/en/crop.gif
./demo/frame-gate.sh --only demo/out/preview/ja/select-reorder.gif
# 明示したときだけ、不良コマを除去して自動再検査
./demo/frame-gate.sh --fix --only docs/media/en/crop.gif
# Docker 不要の規則・重複排除・時刻・select 式のテスト
python3 -B demo/gate/selftest_gate.py
```

2 倍 Lanczos 拡大、英語は `eng`、日本語は `jpn+eng`、`--psm 11`、
`xargs -P 6` で文字を読みます。判定は次のとおりです。

- A: 「Place Images & Text」または「画像・テキストを配(置)」があるのに、
  Ask AI / OCR Note / Compare / 画像についてAI / ノートOCR / 比較 のどれもない。
- A2: OCR で Uploader 上部の Add Images to / Select Images / Take Photo /
  画像を追加 / 画像を選択 / 写真を撮るが読め、選択済みの目印
  （Selected: / 選択済み / 選択中 / Image Size / 画像サイズ / Upload & Insert /
  アップロードして挿入 / Clear All / すべてクリア）がないコマを画素でも検査します。
  ホストの ffmpeg で拡大前画像の幅 93% に最も近い列（幅 390 なら x=363）を
  `crop=1:ih:x:0`、rgb24 で読み、RGB (143,171,139) の各成分 ±14 以内が
  縦に 12 画素以上連続する塊を数えます。1〜2 塊なら失敗、3 塊以上なら正常、
  0 塊なら対象外です。ボタンの OCR 文は不要ですが、上部の目印が読めないコマは
  対象外です。JSON の `a2_button_blocks` に実測数を記録します。
  [固定 PNG と較正値](gate/fixtures/README.md) は撮り直し後もテストに使います。
- B: 「Loading BenchLens」または「JavaScript may not be working」がある。
- C: 日本語で「読み込み」を含み、空白を除く全文が 12 文字未満。
  `lazy-load.gif` は C の対象外です。

A・C の疑いがあるコマだけは 3 倍でも再読し、同じ条件が再現した場合に失敗とします。
`demo/out/frame-gate.json` に GIF・全コマ番号・OCR 文・再読文・失敗条件を保存し、
失敗または OCR/エンコード等のエラーで終了コード 1 にします。
`./demo/make-media.sh --fix` を明示した場合は同じ撮影の中で修正と再検査を行います。合格後はコンテナ確認、docs への差し込み、環境基準の更新まで続けます。

`--fix` は元 GIF と対象 MP4 を `demo/out/frame-gate-backup/take-*/` に退避してから
上書きします。A2 を含む全失敗条件が除去対象です。GIF は select と palettegen/paletteuse で不良コマを除き、
残った各コマの表示時間を保ちます。幅 390・2,000,000 バイト以下・5 秒以上を検証します。
同名 MP4（公開素材なら `demo/out/<lang>/<id>.mp4`、preview なら GIF と同じ場所）も、
ffprobe で得た GIF fps による `[コマ番号/fps, (コマ番号+1)/fps)` を除去します。
MP4 も 5 秒未満になる場合は修正に失敗します。修正後は GIF を全コマ再検査し、
失敗が残れば終了コード 1 です。JSON の `before_fix` に元の検査結果を残します。
撮影記録や MEDIA.md の容量・時間等はこの修正コマンドでは更新しないため、修正後に確認してください。

撮影時には index.html の起動用表示と App.jsx の読み込み専用画面が消え、
通常の `.app-container` が現れてから台本を始めます。起動からその時刻の 0.05 秒前までを
既存の cut と結合・正規化して除去します。ページの DOM やアプリのコードは変更しません。
OCR には読み違いがあるため、採用時には既存の目視検査も行ってください。
