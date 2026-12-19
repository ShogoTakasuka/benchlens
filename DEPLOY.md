# Deploying on a shared GPU server (Linux, non-admin)

This guide supplements the [README](README.md) for one specific scenario:
running BenchLens **with a local Ollama for AI features** on a shared Linux server that has an NVIDIA GPU, as a regular
user without `sudo`. If you do not need the AI features, or you run on a
personal machine, the README quick start is all you need.

Tested on Ubuntu 22.04 with an NVIDIA GeForce RTX 3090 (24 GB) and Docker
Engine + NVIDIA Container Toolkit. 日本語版は末尾にあります。

## 1. Choosing a vision model (RTX 3090 / 24 GB class)

The AI features need a **vision** model. With Ollama, the Qwen2.5-VL family
is a good starting point:

| Model | VRAM (approx.) | Role |
|---|---|---|
| `qwen2.5vl:7b` | 6–8 GB | **Default (recommended)**: leaves room for other users on a shared GPU |
| `qwen2.5vl:32b` | 21–24 GB | Higher accuracy; occupies almost the whole card, use only when the GPU is yours |
| `qwen2.5vl:3b` | 3–4 GB | Fallback when the GPU is busy |

- The example in §4 uses `qwen2.5vl:7b`. To switch, update `model` in
  the JSON configuration and pull the new model once.
- `OLLAMA_KEEP_ALIVE=5m` (compose default) releases VRAM five minutes after
  the last request, as a courtesy on shared hosts.

## 2. Pre-flight checks (read-only, run on the server)

None of these change anything:

```bash
id                                  # are you in the docker group?
nvidia-smi                          # GPU free? other users' usage?
docker info | grep -i nvidia        # NVIDIA Container Toolkit present?
df -h ~                             # disk: models take 6–25 GB
ss -tln | grep ':8081'               # port collision? (Ollama's 11434 is not published)
```

## 3. When you need the administrator

| Finding | Ask for |
|---|---|
| `id` does not list `docker` | membership in the docker group (`usermod -aG docker <user>`) |
| `docker info` shows no nvidia runtime | NVIDIA Container Toolkit installation |
| you want phones/other hosts to reach the app directly | firewall / port opening for the published port |
| less than ~30 GB free | a different storage location |

Until a port is opened, use the loopback bind plus an SSH tunnel (§5).

## 4. Deploy (no admin rights needed)

```bash
git clone https://github.com/ShogoTakasuka/benchlens.git
cd benchlens
```

Create `.env` with these settings.

```bash
# required: a long random secret (the app refuses the placeholder)
JWT_SECRET=<output of: python3 -c "import secrets; print(secrets.token_hex(32))">

# Will phones/other hosts reach the app over plain HTTP (an opened port with
# no TLS proxy)? Then set this to false, or their browsers discard the login
# cookie. Access via an SSH tunnel to localhost works with the default (true).
SESSION_COOKIE_SECURE=false

# Optional: a fixed eLabFTW target for the /api/elabftw/* proxy. Users
# connect through their own profiles, so leave this unset unless you need it.
# ELABFTW_URL=https://elabftw.example.org

# Bundled Ollama is the default LLM and accepts images.
LLM_KIND=ollama
LLM_URL=http://ollama:11434
LLM_MODEL=qwen2.5vl:7b
LLM_IMAGES=true
LLM_LOGIN_ROOT=/app/llm-homes
```

> **Plain HTTP is not encrypted.** Without TLS, passwords and eLabFTW API
> keys cross the network readable by anyone on the path. Use HTTPS (a TLS
> reverse proxy, see below) or an SSH tunnel (§5).

### Account setup

The three settings accept `true` or `false` and default to `true`.
`SELF_REGISTER` lets people register themselves. `ADMIN_VALIDATE` makes
self-registrations wait for administrator approval. `ADMINS_CREATE_USERS`
lets administrators create accounts.

`MAX_PENDING_USERS` sets the pending registration limit (default 100).
It must be an integer of at least 1. An invalid value stops startup.
At the limit, self-registration is paused and **Manage Users** shows the
reason. Registration resumes when the pending count drops below the limit.

BenchLens has two roles, administrator and user. On the first startup after an
upgrade, existing accounts become active, and the account with the smallest
ID becomes administrator if none exists. On a new database, the first person
to self-register becomes an active administrator immediately. Keep
`SELF_REGISTER=true` until that first administrator is set up. At least one
active administrator must remain.

Administrators open **Profiles → Manage Users**, next to **Edit Account**, to
approve or reject pending registrations, change roles, and disable or enable
accounts. Disabling signs the person out, cancels pending LLM sign-ins, and
keeps saved LLM logins. With account creation enabled, enter a username under
**Create user** and give the user the passphrase displayed there. It is shown
once, expires after 24 hours, and can be reissued until the user sets a
password. The user enters it in the Password field on the login screen, then
sets their own password.

New passwords for registration, first-time setup, and account edits must
have 12–100 characters and at most 72 UTF-8 bytes. Existing shorter passwords
still work for sign-in and to confirm account edits or deletion.

Five failed sign-ins start a wait in a 60-second window. A browser with a
device cookie for the submitted account has its own budget. Other attempts
use the account’s budget, or the normalized name’s budget if the name is
unknown. BenchLens admits these attempts at intervals of at least 250 ms,
with up to two bcrypt checks in flight per server process and a maximum
queue wait of four seconds. A correct, unexpired one-time passphrase works
during an account’s wait. The same wait applies to incorrect passphrases
and to password sign-ins.

A browser can remember up to four accounts. Each account keeps up to 20
device tokens for 90 days, replacing the oldest first. Password resets
revoke all of the account’s tokens. Changing your password keeps the token
for the current device.

Register your own administrator account immediately after deployment. Share
the BenchLens URL only after you have registered.

In **Manage Users**, use **Reset password** for another active account that
has a password. This signs the person out everywhere, removes their saved
eLabFTW profiles and Claude and ChatGPT sign-ins, and issues a one-time
passphrase. The person must enter their eLabFTW connection details and sign
in to their LLMs again. Their LLM and model selections are kept.

If the only administrator cannot sign in, including after an upgrade, run
this on the server. Replace `<username>` with the exact stored username and
quote it if it contains spaces.

```sh
docker compose exec mobile-app python manage_users.py reset-admin -- '<username>'
```

The command works while BenchLens is running. It performs the same reset,
makes the selected account an active administrator, and prints the one-time
passphrase only to the terminal. Enter it in the Password field on the login
screen, then set a new password. The passphrase expires after 24 hours.
For a native deployment, run `python manage_users.py reset-admin -- '<username>'`
as the OS user running BenchLens. Run BenchLens with one server worker.

If `LLM_CONFIG` is set, BenchLens uses the JSON configuration and ignores
the short form above.
For an existing installation, remove the legacy environment settings
before starting. BenchLens stops on legacy names even with
`LLM_CONFIG` set. See the [migration table](README.md#migrate-old-settings).

```bash
docker compose --profile llm -f docker-compose.yml -f docker-compose.gpu.yml up -d --build

# pull the vision model once (about 6 GB for the 7B model)
docker compose exec ollama ollama pull qwen2.5vl:7b

# checks
curl http://localhost:8081/health              # {"status":"healthy", ...}
docker compose exec ollama ollama list         # the pulled model is listed
docker compose logs mobile-app | grep "started successfully"
# /api/llm/status requires a login: after signing in, the app's Add-ons page
# lists the AI panels only when the model server is reachable.
docker compose exec ollama ollama ps           # after a first AI request: PROCESSOR should say "100% GPU"
```

When starting or recreating services, use the same profile and both
Compose files so the GPU reservation is applied. The
Ollama-only build uses `INSTALL_LLM_CLI=none` by default. For Claude or
ChatGPT builds, the [README CLI section](README.md#optional-cli-support)
lists the CLI build arguments and pinned versions.

In BenchLens, each user can pick an LLM on the Addons page. Keep CLI
login records outside daily backups. Compose mounts the `llm-homes`
named volume at `/app/llm-homes`, separate from `/app/data`. Data (accounts, encrypted API keys)
lives in the `app-data` volume and survives rebuilds. **Back up the whole
data directory, not just the database**: the encrypted API keys can only be
decrypted with `JWT_SECRET` *and* the salt file stored next to the DB.

```bash
docker compose cp mobile-app:/app/data ./data-backup   # mobile_app.db + encryption_salt.bin
```

Keep `JWT_SECRET` (from `.env`) with the backup. Restoring only
`mobile_app.db` into a fresh volume makes every stored key unreadable.

### Reverse proxy

Forward the original `Host` header, including any explicit port, and pass the
browser's `Origin` header through unchanged. BenchLens uses
`SESSION_COOKIE_SECURE` to determine the public scheme for write requests.
For example, in the nginx location for BenchLens:

```nginx
proxy_pass http://127.0.0.1:8081;
proxy_set_header Host $http_host;
proxy_set_header X-Forwarded-Proto $scheme;
```

Add the name people open to `ALLOWED_HOSTS` in `.env`, for example
`ALLOWED_HOSTS=bench.example.org`, and restart. BenchLens answers with HTTP
421 under any other name, so that other web pages cannot reach it through
a visitor's browser. IP addresses and `localhost` need no setting. If people
open an installation by name (including `*.local` and `*.ts.net`), set
`ALLOWED_HOSTS` before they do.

If a write returns `cross_site`, check that the browser is on the BenchLens
URL and that the backend receives the public hostname and port in `Host`.
With `SESSION_COOKIE_SECURE=true`, open BenchLens over HTTPS except on
`localhost` or a loopback address. Scripts can send requests without an
`Origin` header.

If you serve BenchLens over HTTPS with `SESSION_COOKIE_SECURE=false`,
BenchLens accepts both HTTP and HTTPS origins for same-host, same-port writes.
BenchLens does not send HSTS. Decide whether to enable it at the reverse
proxy for each hostname. The policy applies to all ports on that hostname.

Behind Docker, BenchLens sees all clients as the same source. Sign-ins use
separate lanes (see [Limits](#limits)), so a flood of unknown-device sign-ins
or registrations does not block recognized devices, password changes or the
other lane. A flood still costs the one server process work: requests sent
with no gap, even rejected ones, make everyone's answers slower. If BenchLens
is reachable from outside your local network, rate-limit `/api/auth/login`
and `/api/auth/register` per client at the reverse proxy. Also set
`client_max_body_size`: nginx's default is 1 MB, so photos get 413. `110m`
fits the default 100 MiB limit; raise it together with `PROXY_MAX_BODY_MIB`.
Add the zones in `http` and the rest in the BenchLens `server` block.

```nginx
# In http
limit_req_zone $binary_remote_addr zone=benchlens_login:10m rate=1r/s;
limit_req_zone $binary_remote_addr zone=benchlens_register:10m rate=1r/s;

# In the BenchLens server
client_max_body_size 110m;

location = /api/auth/login {
    limit_req zone=benchlens_login burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8081;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
}

location = /api/auth/register {
    limit_req zone=benchlens_register burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8081;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

### Limits

BenchLens limits sizes and shared work. "Weak" means there is little evidence
for the value. When you raise `PROXY_MAX_BODY_MIB`, raise eLabFTW's own
`MAX_UPLOAD_SIZE` and the limits on every proxy in front of BenchLens too.

| Protects | Value | Basis | Change |
|---|---|---|---|
| Relay request and reply body (`/api/proxy/`, `/api/elabftw/`) | 100 MiB | eLabFTW's default `MAX_UPLOAD_SIZE` is 100M | `PROXY_MAX_BODY_MIB`, integer ≥ 1 (else startup stops) |
| AI body (`/api/llm/ask`, `/api/llm/extract`) | 32 MiB | Largest screen-made body is 16 MiB, about 22.4 MiB as base64 | No |
| Elements in an AI body (`/api/llm/ask`, `/api/llm/extract`) | HTTP 413 if the total count of `,`, `[` and `{` exceeds 300,000. Same message as for an oversized AI body | A request with 20 photos totaling 16 MiB and a 1 million character question containing 150,000 commas goes through. Other evidence is weak | No |
| Any other body | 64 KiB | Weak | No |
| Relay requests | 32 per user; more wait up to 30 s, then 503 | A smaller number risked missing images behind an HTTP/2 front proxy; otherwise weak | No |
| Database sessions | 16 at once, up to 1,000 waiting for up to 10 s. Over: 503 (`db_busy`, `Retry-After: 5`). Sessions that follow an earlier change in the same request can wait beyond these queue limits. | Weak | No |
| Stalled transfer | 60 s without the next part | Weak | No |
| AI questions | 4 per user (counted before the body is read), 16 in total (counted after the body arrives). Bodies held at once: 512 MiB in total, counted by bytes received. Over: 429, which can come after the upload finished | 4 AI screens, library default 4. 16 × 32 MiB = 512 MiB; 4 users at 4 each fill 16 | No |
| Receiving an AI body | 300 s in total (408) | Weak | No |
| Status checks | 2 per user at once, up to 32 waiting per user, then 429 | Weak | No |
| Claude/ChatGPT sign-in starts | 4 per user, 32 in total | 32 matches the library default; no other basis | No |
| Name resolution (servers users choose) | 16 in total, 2 per user, 10 s; extra ones wait | Weak | No |
| Sign-in lanes, 2 workers each | Unknown device: one start per 0.25 s, wait ≤ 4 s. Registration: the same, a separate lane. Account owner (recognized device, current-password check, setting a password): wait ≤ 15 s, 4 per account. Over: 429 | Weak | No |
| Failed sign-ins | 5 per 60 s; 4,096 rows in each of two groups (account/name, device/session) | Weak | No |
| Sessions per user | 20; those expiring first end first | Matches the 20 remembered devices; no other basis | No |
| Connections per user, API key length | 20, 256 characters | 20 as above; eLabFTW keys are 84 characters (3.6.7–5.2.0) or 32 (6.1.0) | No |

BenchLens waits about 1 second after releasing the queue slot and database
transaction before replying with a 429 under `/api/auth/*` or a
duplicate-username registration error (400). Up to 1,000 replies can wait
at once. Any further replies are sent immediately.

An AI request with a non-string item in `images` returns 422 with one
validation error. A 422 response includes at most 20 validation errors.

Dedicated threads: AI questions 32, sign-in starts 32, status checks and
cancellations 16, name resolution 16. Questions and sign-in starts are counted
separately. The optional LLM JSON keys `max_commands_per_login` (default 4)
and `max_commands_total` (default 32) are the library's own CLI limits. For
questions BenchLens's 4 and 16 apply first, so raising them allows no more;
lowering them makes the library refuse earlier with the same busy message.

Keep Uvicorn at one worker because each worker has its own limits and only
one can hold the account recovery lock. A restart clears queues and in-flight
counts. Failed sign-in counts are kept in the database.

For the standard Docker image, use 1 GB as a starting point for `mem_limit`
without AI and 4 GB with AI. These figures exclude the memory used by the
actual `claude` and `codex` CLI processes.

When starting Uvicorn without Docker, use `--loop asyncio` to keep relay
memory use low and `--http h11` to limit the size of request headers and URLs.

What people see, and the name in the server log:

| Where | English | 日本語 | Log name |
|---|---|---|---|
| Upload, saving through the relay (413) | The file is too large (limit 100 MiB). Make it smaller and send it again. | ファイルが大きすぎます(上限 100 MiB)。小さくしてから送ってください。 | `body_too_large` |
| Any other request (413) | The request is too large. | 送る内容が大きすぎます。 | `body_too_large` |
| AI panels, body too large (413) | The input is too large. Shorten the text or use fewer images. | 入力の量が多すぎます。文を短くするか、画像を減らしてください。 | `body_too_large` |
| AI panels, body too slow (408) | The request timed out. Please try again. | 待ち時間の上限に達しました。もう一度試してください。 | `llm_body_timeout` |
| Upload stopped (408) | The upload stopped partway. Check your connection and send it again. | 送信が途中で止まりました。通信の状態を確かめて、もう一度送ってください。 | `body_stalled` |
| eLabFTW reply too large (502) | The reply from eLabFTW is too large (limit 100 MiB). Open large files in eLabFTW itself. | eLabFTW からの返事が大きすぎます(上限 100 MiB)。大きなファイルは eLabFTW の画面で開いてください。 | `reply_too_large` |
| Compressed reply (502) | BenchLens could not read the reply from eLabFTW. Tell your administrator. | eLabFTW からの返事を読めませんでした。管理する人に伝えてください。 | `reply_unreadable` |
| Relay busy (503) | BenchLens is busy right now. Please wait a moment and try again. | いま混み合っています。少し待ってからもう一度試してください。 | `relay_busy` |
| AI busy (429) | The AI is busy right now. Please wait a moment and send it again. | いま AI が混み合っています。少し待ってからもう一度送ってください。 | `ask_busy`, `status_busy` |
| AI status not checkable | BenchLens could not check the AI right now. Open this screen again to retry. | いま AI の状態を確かめられませんでした。この画面を開き直してもう一度確かめてください。 | none |
| Sign-in starts full (429) | Too many sign-ins are waiting to finish. Try again in a moment. | ログインの完了待ちが上限に達しました。少し待ってからもう一度試してください。 | `login_start_busy` |
| Sign-in screen (429) | Too many login attempts. Try again shortly. | ログインの試行回数が多すぎます。少し待ってからやり直してください。 | none |
| Profiles, 21st connection (409) | You can keep up to 20 connections. Delete one you do not use, then add this one. | 接続設定は 1 人 20 件までです。使わない物を消してから足してください。 | `profile_limit` |
| Profiles, long key (400) | The API key is too long. Paste only the key created in eLabFTW. | API キーが長すぎます。eLabFTW で作ったキーだけを貼り付けてください。 | `api_key_too_long` |

The log line reads `limit hit: name=<name> count=<n> user=<first 8 characters
of the user id, or ->`, at most once a minute per name, with the count since
the previous line. `send_stalled` (a reply that could not be sent for 60 s)
is logged the same way. The line carries no keys, bodies or full addresses.

#### Good to know when installing

- If a reply without a length header grows past the limit midway, people see
  a network error, and Uvicorn logs the interrupted reply.
- Keep `login_root` and its parent folder in a location where other users
  cannot write.
- The distributed compose file raises the limit on open files for BenchLens
  and caps the size of its container log. If you run BenchLens without
  compose, raise the open-file limit (`ulimit -n`) yourself. If the host
  already manages container logs another way, remove the `logging` setting
  from the compose file or make it match. With log rotation on, the log of a
  flood of requests is pushed out quickly, so an administrator
  investigating afterwards may find no record of it.

#### Known weaknesses

- Under heavy database load, BenchLens limits concurrent sessions to reduce
  the risk of stopping. If the queue is full or the wait times out, BenchLens
  returns HTTP 503 (BenchLens is busy). If this keeps happening, check the load
  on BenchLens.
- Heavy traffic reaching BenchLens directly can delay other users, cause
  server errors or stop BenchLens. Put the [nginx example](#reverse-proxy) in
  front of BenchLens to reject login and registration floods. Keep the
  BenchLens port private and block the source of the flood. Give nginx enough
  file descriptors (for example, with `worker_rlimit_nofile`) to avoid HTTP
  500 errors in nginx itself.
- Heavy traffic to other addresses of BenchLens can delay other users by
  several seconds even through the example nginx setup, which only limits
  login and registration. Add per-client rate limits for them at the proxy or
  block the source of the flood.
- When signed-in accounts exhaust the shared capacity for receiving AI
  requests, AI questions with photos may be rejected for everyone until the
  request body deadline. Text-only questions can still go through. Disable
  the accounts involved in **Manage Users**.
- Everyone using BenchLens shares the eLabFTW API rate limit for BenchLens's
  source IP. When many people use it at once, eLabFTW can return HTTP 429 and
  listing or saving experiments may fail. Check the rate-limit settings on eLabFTW.

## 5. Reaching the app before a port is opened

From your workstation, tunnel through SSH (replace `<gpu-server>` with the
host alias from your `~/.ssh/config`):

```bash
ssh -N -L 8081:localhost:8081 <gpu-server>
```

then open <http://localhost:8081>. For direct access from phones, ask the
administrator to open a port, then set `BIND_ADDR=0.0.0.0` (and `HOST_PORT`
if the opened port differs from 8081) in `.env` and run the `up -d` command
from §4 again.

## 6. Known failure mode: Ollama loses the GPU

On some hosts a running Ollama container can lose GPU access after a host
`systemd` reload or driver update (a known NVIDIA Container Toolkit issue).
Symptoms: the AI panels are still shown, but AI requests time out;
`docker compose exec ollama ollama ps` shows `100% CPU`. Recovery:

```bash
docker compose --profile llm -f docker-compose.yml -f docker-compose.gpu.yml up -d --force-recreate ollama
```

The permanent fix is a host-level setting and needs the administrator.

## 7. Stop / remove

```bash
docker compose --profile llm down        # stop containers (models and DB stay in volumes)
docker compose --profile llm down -v     # remove volumes too (when leaving the server)
```

---

## 日本語版: 共有 GPU サーバー(Linux、非管理者)へのデプロイ

本ガイドは README の補足で、**NVIDIA GPU 搭載の共有 Linux サーバーで、
sudo なしの一般ユーザーが手元の Ollama を使う**場合の手順です。AI 機能が不要な場合や個人マシンで動かす
場合は README のクイックスタートだけで足ります。Ubuntu 22.04 + RTX 3090
(24 GB)+ Docker Engine + NVIDIA Container Toolkit で検証済み。

**1. モデル選定**: 視覚対応モデルが必須。例は `qwen2.5vl:7b`(6–8 GB、
共有 GPU 向け推奨)。`qwen2.5vl:32b` は 24 GB をほぼ占有するため専有時のみ。
`OLLAMA_KEEP_ALIVE=5m` で推論後 5 分で VRAM を解放。

**2. 事前チェック(読み取りのみ)**: `id`(docker グループ)、`nvidia-smi`、
`docker info | grep -i nvidia`、`df -h ~`、`ss -tln | grep ':8081'`。

**3. 管理者依頼が必要な項目**: docker グループ未所属 / nvidia ランタイム
なし / 外部からの直接アクセス用ポート開放 / ディスク不足。開放までは
loopback + SSH トンネル(§5)。

**4. デプロイ**。BenchLens のチェックアウトで `.env` を作り、
`JWT_SECRET` に `python3 -c "import secrets; print(secrets.token_hex(32))"`
で生成した値を書きます。スマホから TLS なしの HTTP でアクセスするなら
`SESSION_COOKIE_SECURE=false` も設定します。SSH トンネル経由の localhost
アクセスは既定の `true` で使えます。

> **平文の HTTP は暗号化されません。** TLS なしでは、パスワードと eLabFTW の API キーが、通信の途中にいる人に読める形で流れます。HTTPS(TLS のリバースプロキシ)か、SSH トンネル(§5)を使ってください。

`SELF_REGISTER` は自分での登録を、`ADMIN_VALIDATE` は自分で登録した利用者に対する管理する人の確認を、`ADMINS_CREATE_USERS` は管理する人による利用者の作成を有効にします。値は `true` または `false` で、既定はすべて `true` です。

`MAX_PENDING_USERS` は確認待ちの登録の上限です。既定は100件で、1以上の整数を指定します。値が正しくない場合は起動を止めます。上限に達すると自分での登録を一時停止し、**利用者の管理** に表示します。確認待ちの件数が上限を下回ると登録を再開できます。

BenchLens の役割は「管理する人」と「利用者」です。更新後の最初の起動で、既存の利用者は全員「使える」状態になり、管理する人がいなければ、ID がいちばん小さい人が管理する人になります。空のデータベースでは、最初に自分で登録した人が確認なしで使える管理する人になります。最初の管理する人が登録するまでは `SELF_REGISTER=true` にします。使える管理する人は少なくとも1人必要です。

管理する人はプロファイル画面の **アカウント編集** の隣にある **利用者の管理** から、確認待ちの登録を確認または拒否し、役割や利用状態を変更します。使えなくした利用者はログアウトされ、進行中の LLM ログインは取り消されます。保存済みの LLM ログインは残ります。作成が許可されている場合は **利用者を作る** にユーザー名を入力し、表示された合言葉を本人に伝えます。合言葉は1回だけ表示され、24時間で切れます。本人がパスワードを設定するまでは出し直せます。本人はログイン画面のパスワード欄に合言葉を入力してから、自分のパスワードを設定します。

登録、初回設定、アカウント編集で新しく決めるパスワードは、12〜100文字かつ UTF-8 で72バイト以内にしてください。すでに設定した短いパスワードも、ログインやアカウント編集・削除の確認に引き続き使えます。

ログインに5回失敗すると、60秒の集計時間が終わるまで待つ必要があります。入力したアカウントの端末の印がある場合は端末ごとに数え、それ以外はアカウントごとに数えます。アカウントが見つからない場合は表記を揃えたユーザー名ごとに数えます。入力したアカウントの印がない場合、サーバーの各プロセスで受付を250ミリ秒以上空け、bcrypt の計算を同時に2件までに絞ります。順番待ちの上限は4秒です。アカウントが待ち時間中でも、合っている有効期限内の1回限りの合言葉は使えます。間違った合言葉とパスワードでのログインには同じ待ち時間が適用されます。

1つのブラウザに最大4アカウントの印を保持できます。印の有効期間は90日で、1アカウントにつき最大20件を保持し、古いものから入れ替えます。パスワードの再設定ではそのアカウントの印をすべて無効にし、自分でパスワードを変更した場合は操作に使った端末の印だけを残します。

設置したらすぐ、設置した人が管理する人として登録してください。登録が済んでから、BenchLens の URL をほかの人に知らせてください。

ほかの人がパスワードを忘れたら、**利用者の管理** で、パスワードがある使える利用者の **パスワードを再設定する** を選びます。本人はすべての端末からログアウトし、保存した eLabFTW のプロファイルと Claude・ChatGPT のログインが消えます。表示された1回限りの合言葉を本人に伝えてください。本人は eLabFTW の接続情報を入れ直し、LLM にもう一度ログインします。選んだ LLM とモデルは残ります。

更新後などに、管理する人が1人しかおらずログインできない場合は、サーバーの端末で次のコマンドを実行します。`<username>` を登録されているとおりのユーザー名に置き換え、空白がある場合は引用符で囲みます。

```sh
docker compose exec mobile-app python manage_users.py reset-admin -- '<username>'
```

BenchLens の稼働中に実行できます。同じ再設定を行い、指定した利用者を使える管理する人にし、1回限りの合言葉を端末にだけ表示します。ログイン画面のパスワード欄に合言葉を入力し、新しいパスワードを設定してください。合言葉は24時間で切れます。直接起動する構成では、BenchLens を実行している OS 利用者で `python manage_users.py reset-admin -- '<username>'` を実行してください。BenchLens のサーバーワーカーは1つで起動してください。

Ollama には上の例の `LLM_KIND=ollama`、`LLM_URL=http://ollama:11434`、
`LLM_MODEL=qwen2.5vl:7b`、`LLM_IMAGES=true`、`LLM_LOGIN_ROOT=/app/llm-homes` を
設定します。1 つの口が既定になり、画像を使えます。`LLM_CONFIG` を指定すると
JSON を使い、短い書き方の設定は使いません。移行時は古い環境変数を削除します。残っていると
`LLM_CONFIG` があっても起動を止めます。[古い設定から移す](README.md#古い設定から移す)

CLI の追加と版指定は [README の CLI の手順](README.md#cli-を追加する) を
参照してください。この例は既定の `INSTALL_LLM_CLI=none` で動きます。

起動・再作成は Ollama のプロファイルと 2 つの Compose ファイルを指定します。

```sh
docker compose --profile llm -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
docker compose exec ollama ollama pull qwen2.5vl:7b
```

`/health`、`docker compose exec ollama ollama list`、ログイン後にアドオンの
ページから LLM を選べることを確認します。最初の AI 要求の後に
`docker compose exec ollama ollama ps` で `100% GPU` を確認します。

アカウントのデータは `app-data` に保存されます。毎日の控えには
`docker compose cp mobile-app:/app/data ./data-backup` で DB と
`encryption_salt.bin` の両方を含め、`JWT_SECRET` も控えます。
CLI ログイン用の名前付きボリューム `llm-homes` は `/app/llm-homes` にあり、
毎日の控えから外します。

### リバースプロキシ

元の `Host` ヘッダーをポート番号ごと転送し、ブラウザーの `Origin` ヘッダーをそのまま通してください。BenchLens は書き込みの際に `SESSION_COOKIE_SECURE` で公開側の方式を判断します。nginx では BenchLens の location に次を設定します。

```nginx
proxy_pass http://127.0.0.1:8081;
proxy_set_header Host $http_host;
proxy_set_header X-Forwarded-Proto $scheme;
```

開く時に使う名前を `.env` の `ALLOWED_HOSTS` に足して（例: `ALLOWED_HOSTS=bench.example.org`）、起動し直してください。それ以外の名前で開くと、BenchLens は HTTP 421 で断ります。ほかのウェブページが、利用者のブラウザーを通して BenchLens に届くのを防ぐためです。IP アドレスと `localhost` は設定なしで使えます。名前（`*.local` や `*.ts.net` を含む）で開く場合は、開く前に `ALLOWED_HOSTS` を設定してください。

書き込みで `cross_site` が返る場合は、ブラウザーで BenchLens の URL を開いていることと、バックエンドに届く `Host` に公開側のホスト名とポート番号が入っていることを確認してください。`SESSION_COOKIE_SECURE=true` の場合は、`localhost` とループバックアドレスを除き HTTPS で開いてください。スクリプトは `Origin` ヘッダーを付けずに要求を送れます。

HTTPS で公開しても、`SESSION_COOKIE_SECURE=false` では書き込みの送り元の HTTP と HTTPS を区別しません。BenchLens は HSTS ヘッダーを送りません。リバースプロキシで HSTS を有効にするかは運用者がホスト名ごとに決めてください。その名前のすべてのポートに効きます。

Docker 経由では、BenchLens からすべてのクライアントが同じ接続元に見えます。ログインは別々の列で処理するため([上限](#上限)を参照)、知らない端末のログインや登録の連打でも、認識済みの端末、パスワードの変更、もう一方の列は止まりません。ただし連打はサーバーの1つのプロセスに負荷をかけます。間隔を空けない連打は、断られる要求でも、ほかの人の応答を遅くします。ローカルネットワークの外から BenchLens にアクセスできる場合は、リバースプロキシで接続元ごとに `/api/auth/login` と `/api/auth/register` を制限してください。`client_max_body_size` も設定します。nginx の既定は 1 MB で、写真が 413 になります。既定の 100 MiB には `110m` が合います。`PROXY_MAX_BODY_MIB` を上げるときは合わせて上げてください。`limit_req_zone` は `http` に、残りは BenchLens の `server` に書きます。

```nginx
# http 内
limit_req_zone $binary_remote_addr zone=benchlens_login:10m rate=1r/s;
limit_req_zone $binary_remote_addr zone=benchlens_register:10m rate=1r/s;

# BenchLens の server 内
client_max_body_size 110m;

location = /api/auth/login {
    limit_req zone=benchlens_login burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8081;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
}

location = /api/auth/register {
    limit_req zone=benchlens_register burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8081;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

### 上限

BenchLens は、本文の大きさや共有する処理に上限を設けています。「根拠が弱い」は、値を裏付ける材料が少ないという意味です。`PROXY_MAX_BODY_MIB` を上げるときは、eLabFTW 側の `MAX_UPLOAD_SIZE` と、BenchLens の前にあるすべてのプロキシの上限も上げてください。

| 守る物 | 値 | 根拠 | 変えられるか |
|---|---|---|---|
| 中継の送りと受けの本文(`/api/proxy/`、`/api/elabftw/`) | 100 MiB | eLabFTW の既定の `MAX_UPLOAD_SIZE` が 100M | `PROXY_MAX_BODY_MIB`(1以上の整数。違えば起動を止める) |
| AI の本文(`/api/llm/ask`、`/api/llm/extract`) | 32 MiB | 画面が作る最大は 16 MiB で、base64 で約 22.4 MiB | 不可 |
| AI の本文の要素数(`/api/llm/ask`、`/api/llm/extract`) | 本文の `,`、`[`、`{` の合計が 300,000 を超えると HTTP 413。AI の本文が大きすぎる場合と同じ文を表示 | 写真 20 枚・合計 16 MiB と、`,` を 15 万個含む 100 万字の問いを組み合わせた要求は通る。それ以外の根拠は弱い | いいえ |
| そのほかの本文 | 64 KiB | 根拠が弱い | 不可 |
| 中継の件数 | 1人 32 件。超えた分は 30 秒まで待ち、503 | 少ないと HTTP/2 の前段で画像が欠ける恐れがあった。ほかは根拠が弱い | 不可 |
| データベースの会話 | 同時 16 件、待ちは最大 1,000 件・10 秒。超えたら 503 (`db_busy`、`Retry-After: 5`)。同じ要求で先に変更を行った後の会話は、待ち件数と時間の上限を超えても待つ。 | 根拠が弱い | 不可 |
| 進まない通信 | 次の塊が 60 秒来ない | 根拠が弱い | 不可 |
| AI の問い | 1人 4(本文を読む前に数える)、全体 16(本文を受け終わった後に数える)。同時に抱える本文は全体で 512 MiB まで(実際に届いた量で数える)。超えたら 429。送り終えた後に断られることがある | AI を呼ぶ画面が 4 つ、部品の既定も 4。16 × 32 MiB = 512 MiB。4人が 4 件ずつで 16 | 不可 |
| AI の本文の受け取り | 全体で 300 秒(408) | 根拠が弱い | 不可 |
| 状態の確認 | 1人 2 件が同時、待ちは1人 32 件まで、超えたら 429 | 根拠が弱い | 不可 |
| Claude・ChatGPT のログインの開始 | 1人 4、全体 32 | 32 は部品の既定に合わせた。ほかの根拠なし | 不可 |
| 名前解決(利用者が選んだサーバー) | 全体 16、1人 2、10 秒。超えた分は待つ | 根拠が弱い | 不可 |
| ログインの列(各 2 並列) | 知らない端末: 0.25 秒に 1 回、待ち最大 4 秒。登録: 同じで別の列。本人(覚えた端末、今のパスワードの確かめ、パスワードの設定): 待ち最大 15 秒、1アカウント 4 件。超えたら 429 | 根拠が弱い | 不可 |
| ログインの失敗 | 60 秒に 5 回。表は「アカウント・名前」と「端末・セッション」の2つの枠で、各 4,096 行 | 根拠が弱い | 不可 |
| セッション | 1人 20。期限が近い物から終わる | 覚える端末の上限 20 に合わせた。ほかの根拠なし | 不可 |
| 接続設定、API キーの長さ | 1人 20 件、256 文字 | 20 は上と同じ。eLabFTW のキーは 84 文字(3.6.7〜5.2.0)または 32 文字(6.1.0) | 不可 |

`/api/auth/*` の 429 と登録時のユーザー名の重複(400)は、列の枠とデータベースのトランザクションを解放した後、約 1 秒待って返します。同時に待つ応答は最大 1,000 件です。超えた分はすぐに返します。

`images` に文字列でない要素がある AI の問いは、誤り 1 件の 422 になります。422 の誤りは最大 20 件です。

専用のスレッドは、AI の問い 32、ログインの開始 32、状態と取り消し 16、名前解決 16 です。問いとログインの開始は別々に数えます。LLM の JSON の任意の 2 キー `max_commands_per_login`(既定 4)と `max_commands_total`(既定 32)は部品自身の CLI の上限です。問いでは BenchLens の 4 と 16 が先に効くので、上げても増えません。下げると、部品が同じ「混み合っています」で早く断ります。

Uvicorn のワーカーは 1 つにしてください。上限はワーカーごとに数えられ、アカウント復旧用のロックを持てるワーカーは 1 つだけです。再起動で待ち列と同時数は 0 に戻り、ログインの失敗回数はデータベースに残ります。

標準の Docker イメージでの `mem_limit` の目安は、AI なしで 1 GB、AI ありで 4 GB です。実際に動かす `claude` と `codex` の CLI が使うメモリーは含みません。

Docker を使わずに Uvicorn を起動するときは、中継のメモリー使用量を抑えるために `--loop asyncio` を、要求ヘッダーと URL の大きさを制限するために `--http h11` を付けてください。

画面に出る文は、上の英語版の表に日英の両方があります。表の「Log name」が、サーバーの記録に出る名前です。記録の行は `limit hit: name=<名前> count=<回数> user=<利用者 id の先頭 8 字、ログイン前は ->` で、名前ごとに 1 分に 1 行まで、前の行からの回数を添えます。`send_stalled`(60 秒送れなかった応答)も同じ形です。鍵・本文・宛先の全体は残しません。

#### 設置時に知っておくこと

- 長さのヘッダーがない応答が途中で上限を超えると、利用者には通信エラーが表示され、Uvicorn は応答が途中で切れたことを記録します。
- `login_root` とその親のフォルダは、ほかの人が書ける場所に置かないでください。
- 配布の compose ファイルは、BenchLens が開けるファイルの数の上限を引き上げ、コンテナの記録の大きさを抑えています。compose を使わずに動かすときは、開けるファイルの数の上限(`ulimit -n`)を自分で引き上げてください。ホストがコンテナの記録を別の方式で管理しているときは、compose の `logging` の設定を外すか、その方式に合わせてください。記録を回している間は、大量の要求を受けたときの記録がすぐに押し出されるため、あとから調べる管理者に記録が残らないことがあります。

#### 残る弱点

- データベースが混み合うときは、同時に開くセッションを制限して、BenchLens が停止するリスクを抑えます。待ちの枠がいっぱいか、待ち時間が上限に達すると HTTP 503（いま混み合っています）が返ります。繰り返し起きる場合は、BenchLens の負荷を確認してください。
- 大量の要求が直接届くと、ほかの利用者の応答が遅れ、サーバーエラーが出たり、BenchLens が停止したりすることがあります。[nginx の設定例](#リバースプロキシ)を BenchLens の前に置き、ログインと登録の連打を断ってください。BenchLens のポートは外部に公開せず、連打の接続元を遮断してください。nginx 自体が HTTP 500 を返さないよう、`worker_rlimit_nofile` などで十分なファイル記述子の上限を確保してください。
- BenchLens のそれ以外のアドレスへ大量の要求が届くと、nginx の設定例を使っていても、ほかの利用者が数秒待つことがあります。この例で制限するのはログインと登録です。プロキシで接続元ごとの回数制限を加えるか、連打の接続元を遮断してください。
- ログイン済みのアカウントが AI の本文を受け取る共通の枠を使い切ると、本文の受け取り期限まで、全員の写真つきの問いが断られることがあります。文だけの問いは通ります。**利用者の管理 (Manage Users)** で該当するアカウントを無効にしてください。
- BenchLens を使う全員が、eLabFTW 側で BenchLens の接続元 IP にかかる API の回数制限を分け合います。多くの人が同時に使うと、eLabFTW が HTTP 429 を返し、実験の一覧表示や保存に失敗することがあります。eLabFTW 側の回数制限の設定を確認してください。

**5. ポート開放前のアクセス**: `ssh -N -L 8081:localhost:8081 <gpu-server>`
→ <http://localhost:8081>。スマホ直アクセスは管理者にポート開放を依頼後、
`.env` に `BIND_ADDR=0.0.0.0`(必要なら `HOST_PORT`)を設定して §4 の
`up -d` を再実行。

**6. 既知の障害: Ollama が GPU を失う**: ホストの systemd 再読み込み等で
稼働中コンテナが GPU を失うことがある(NVIDIA Container Toolkit の既知
問題)。症状は AI 要求のタイムアウトと `ollama ps` の `100% CPU`。復旧:
`docker compose --profile llm -f docker-compose.yml -f docker-compose.gpu.yml up -d --force-recreate ollama`。
恒久対策はホスト設定のため管理者依頼。

**7. 停止・撤去**: `docker compose --profile llm down`(volume は残る)、
`docker compose --profile llm down -v`(volume ごと撤去)。
