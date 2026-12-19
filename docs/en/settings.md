---
title: Settings
---

# Settings

BenchLens has a few personal settings: the interface language, the colors and fonts, which optional panels are shown, and your account and profiles. This page explains where to find each one and what it changes. Language, theme and panel choices are remembered by the browser you use; they are not stored on the server.

## Language

The **EN** and **日本語** switch is at the top right of every screen, including the sign-in screen. Tap one to change the interface language immediately. Your choice is remembered in this browser. The default is English.

The language affects:

- all labels and messages of the app,
- the default answer language of the AI panels,
- the language of the prompt for AI captions.

It does not change text that is written into your experiments. Labels that BenchLens adds to a note, such as "Q:", "A:" and the names of the AI features, are always in English. A few screens are shown only in English, for example the cropper and some error prefixes. See [Capture and upload](capture-upload.md).

On a phone, the top-right buttons slide away when you scroll down and return when you scroll up.

![English/Japanese UI toggle](../media/en/extras-lang.gif)
![English/Japanese UI toggle](../media/en/extras-lang.png)

## Add-ons page

The puzzle-piece button at the top right opens the **Addons** page (**アドオン** in Japanese). It is shown on the experiment list and the experiment screen, but not on the sign-in or **Profiles** screens. Tap **← Back** to return to where you were.

Choose **LLM to use for AI** above the optional panels. The account remembers this choice across devices and uses it for all five AI features. Until you choose, BenchLens uses the administrator’s default if one is configured. Sign-in controls for Claude and ChatGPT are below the picker.

The page lists the optional panels. Each row has an **Enabled** check box.

1. Open the **Addons** page.
2. Untick **Enabled** on a panel to hide it, or tick it to show it again.

Switching a panel off removes its button from the experiment screen. The three AI panels (**Ask AI about Images**, **OCR Note to Experiment**, **Compare / Classify / Critique**) are listed only when AI is available in your installation; see [AI features](ai-features.md). Because the AI caption buttons follow **Ask AI about Images**, switching that panel off also hides them. All panels are enabled by default, and your choices are remembered in this browser.

At the bottom of the page you find a short note about adding your own add-on and a link to the source code. Add-ons are program code that an administrator or developer adds to the build; ordinary users do not install them.

![Choose an LLM](../media/en/choose-llm.gif)
![Choose an LLM](../media/en/choose-llm.png)

![Addons](../media/en/extras-addons.gif)
![Addons](../media/en/extras-addons.png)

## Theme: colors and fonts

The panel **Appearance (theme & fonts)** is shown on the **Addons** page, under the list, while its **Enabled** box is ticked. Changes apply immediately and are remembered in this browser.

1. Under **Preset themes**, tap one of **Green**, **Ocean**, **Sunset**, **Berry**, **Slate** or **Dark**.
2. Under **Colors**, fine-tune individual colors with the color pickers: **Primary**, **Accent**, **Background**, **Surface / cards**, **Text**, **Danger**, **Selection** and **Panel**.
3. Choose an **English font** (System, Georgia (serif), Times New Roman, Helvetica, Verdana, Courier New) and a **Japanese font** from the lists.
4. Check the sample line, and tap **Reset to default** to return to the original green theme.

The note view always uses a white background, because saved notes usually assume a light page. If you untick **Enabled** for this panel, only its controls disappear; the theme you chose stays in effect until you reset it.

![Color theming](../media/en/extras-theme.gif)
![Color theming](../media/en/extras-theme.png)

## Account registration and user management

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

![Register and wait for approval](../media/en/accounts.gif)
![Register and wait for approval](../media/en/accounts.png)

![Approve a registration and create a user](../media/en/manage-users.gif)
![Approve a registration and create a user](../media/en/manage-users.png)

## Size and request limits

BenchLens limits sizes so that one person cannot slow everyone. Through the eLabFTW relay, one request or reply may be up to 100 MiB; the administrator sets this with `PROXY_MAX_BODY_MIB` and must raise eLabFTW's `MAX_UPLOAD_SIZE` and any proxy in front (nginx `client_max_body_size`) to match. AI requests are limited to 32 MiB, and each person can keep up to 20 connection profiles; an API key can have up to 256 characters. When a limit is reached, BenchLens shows a message that says what to do, for example "The file is too large (limit 100 MiB). Make it smaller and send it again." The values and all messages are in the table of limits in `DEPLOY.md`.

## Edit your account

1. Sign in and open the **Profiles** screen. If you are connected, tap **Logout** on the experiment list first.
2. Tap **Edit Account**.
3. Fill in **New Username (optional)** and/or **New Password (optional)**. Leave a field empty to keep the current value.
4. Enter your **Current Password (required)**.
5. Tap **Update Account**. A message confirms the update.

Usernames must be 3 to 50 characters.

New passwords for registration, first-time setup, and account edits must
have 12–100 characters and at most 72 UTF-8 bytes. Existing shorter passwords
still work for sign-in and to confirm account edits or deletion.

When you change the password, every other signed-in device or browser of your account is signed out, and only the one you used stays signed in.

## Delete your account

On the **Edit Account** screen, under **Danger Zone**, enter your current password and tap **Delete Account**. The button stays disabled until a password is typed. After you confirm the question, BenchLens deletes your account, saved profiles, sessions, and your LLM login directory. Nothing in eLabFTW is deleted. The API keys themselves remain valid in eLabFTW until you delete them there.

![Delete profile and account](../media/en/accounts-delete.gif)
![Delete profile and account](../media/en/accounts-delete.png)

## Delete a profile

On the **Profiles** screen, tap **Delete** on a profile and confirm **Delete this profile?**. BenchLens forgets the server address and the stored API key. Your data in eLabFTW is not affected, and the key stays valid in eLabFTW until you delete it on the API keys page of your user panel. See [Getting started](getting-started.md) for adding a new profile.

## Sign in to Claude or ChatGPT

On the **Addons** page, find the row for Claude or ChatGPT. The row shows whether you have signed in. Select **Sign in**, then **Open sign-in page**.

- **Claude**. Paste the code shown by Claude in the BenchLens field and select **Finish sign-in**.
- **ChatGPT**. Enter the one-time code shown by BenchLens on the linked page. Select **Finish sign-in** in BenchLens and wait for completion. This device-code feature is experimental. Enable it in your own ChatGPT account settings before starting.

Select **Cancel** to stop a pending sign-in. You can also cancel after reopening Addons. To use the LLM for AI requests, choose it in **LLM to use for AI** when it becomes available.

You can use ChatGPT for AI requests after your administrator has verified and enabled it.

Check each service’s terms yourself. [Claude](https://code.claude.com/docs/en/legal-and-compliance) · [OpenAI](https://openai.com/policies/terms-of-use/)

The AI note mark shows the LLM and its model name when available.

On account deletion, BenchLens attempts to log out each enabled Claude or ChatGPT connection using the user’s login directory, then removes the directory. If logout fails, the directory is still removed, and Claude credentials may remain in macOS Keychain.

In the JSON configuration, add `model_choices` to each LLM entry that
should offer model selection. These are excerpts from three entries.

```json
[
  {"kind": "claude", "model": "CLAUDE_MODEL_ID_1", "model_choices": ["CLAUDE_MODEL_ID_1", "CLAUDE_MODEL_ID_2"]},
  {"kind": "chatgpt", "model": "CHATGPT_MODEL_ID_1", "model_choices": ["CHATGPT_MODEL_ID_1", "CHATGPT_MODEL_ID_2"]},
  {"kind": "ollama", "model": "gemma3:12b", "model_choices": ["gemma3:12b", "qwen2.5vl:7b"]}
]
```

Only the configured choices appear in Addons. BenchLens does not fetch a
model list from the provider for the picker. Replace the placeholders
with exact IDs from the provider. Set a default `model` and include it
and all task-specific `models` in `model_choices`. For ChatGPT, entries with `visibility` set to
`list` in `models_cache.json` in the CLI’s sign-in directory can serve as
a guide. Use Ollama model names installed on your server.

`TLS_VERIFY` applies only to eLabFTW connections. Each HTTP LLM
connection can name a trusted certificate bundle with `ca_file`
(or `LLM_CA_FILE` in the single-connection form). There is no setting that
turns certificate checks off for HTTP LLM connections.

See the repository README for configuring the LLMs, migrating legacy settings, and building the CLI-enabled image.
