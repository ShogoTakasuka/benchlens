---
title: Troubleshooting
---

# Troubleshooting

This page lists common problems, what they usually mean, and what you can do. Some causes are settings that only your administrator can change; in that case, send them the exact message you saw.

## I cannot connect

After you tap **Connect**, BenchLens sends a small test request to eLabFTW. If that request fails, you are returned to the **Profiles** screen, usually without a message. Typical causes:

- **Wrong API key.** The key was mistyped or was deleted in eLabFTW. Create a new key (see [Getting started](getting-started.md)), delete the profile, and add it again with the new key. BenchLens does not test the key when you save a profile, so a wrong key only shows up here.
- **Wrong server URL.** Check the address in your profile. It must be the address of the eLabFTW server itself, for example `https://elab.example.org`.
- **The server uses a self-signed or private certificate.** By default the BenchLens server verifies the certificate of eLabFTW, and it refuses to connect to a server whose certificate it does not trust. Ask your administrator, who can either install a trusted certificate on the eLabFTW server or change the verification setting of the BenchLens installation.
- **The eLabFTW server is down or unreachable from the BenchLens server.** The requests come from the BenchLens server, not from your phone. A server that your phone can open may still be unreachable from the BenchLens host.

If you see **Connection failed:** followed by a reason, the BenchLens server itself refused to start the connection. For example, your sign-in has expired or the profile no longer exists. Log in again and retry.

## "not allowed": the address is refused by the installation

When you add a profile, a red message may start with **server_url is not allowed:**. During use, a similar message starts with **Proxy target not allowed:**. The installation has a policy on which servers BenchLens may contact:

- "...is on a private or local network; this deployment proxies only public eLabFTW servers unless PROXY_ALLOWED_HOSTS lists it." By default only public servers are accepted. An eLabFTW server on your lab network must be added to the installation's allowed list by the administrator, with its scheme and port (for example `http://10.0.0.5:8080`).
- "...is not in PROXY_ALLOWED_HOSTS (scheme, host and port must match an entry)." The installation uses an allowed list, and your address does not match any entry. Ask the administrator to add it, or check that you used the right scheme (`http` or `https`) and port.
- "...the host ... could not be resolved." The name does not resolve. Check for typing errors.
- **server_url must be an http(s) URL with a host.** The address is incomplete or uses another scheme.

You cannot work around this policy in the app. Contact your administrator with the message.

## My session expired

A sign-in lasts 24 hours by default, or less if the account has more than 20 sign-ins and yours is among the oldest. After that, the experiment list may be empty, uploads may fail with a message such as "Request failed with status code 401", or the page may bounce you back to the sign-in screen. Reload the page, log in again, and tap **Connect**. See [Getting started](getting-started.md). Your unsent selection of photos is lost on reload, so upload early when you are near the end of a session.

## Images do not appear

- **A pale box with a dashed border in a note.** Note images are downloaded only when they scroll into view, and not at all while they are inside a closed collapsible section. Scroll to them, or tap the section heading to open it. While a picture is downloading the box shimmers. A box that turns pink means the download failed; check your connection and open the experiment again.
- **Some file types never show.** SVG, PDF and similar attachments are not displayed as images; only common picture types such as JPEG, PNG, GIF, WebP and BMP are. SVG images are left out of **Show Attachments**.
- **The note looks different from eLabFTW.** BenchLens cleans the note before displaying it, which removes scripts, forms and some styling. This affects only the display; when BenchLens saves, it does not alter your existing text.

## The AI panels are missing

The buttons **Ask AI about Images**, **OCR Note to Experiment** and **Compare / Classify / Critique** appear only when your installation has AI enabled and the model server is reachable, and when you have not switched the panel off on the **Addons** page. See [AI features](ai-features.md) and [Settings](settings.md). If the panels appear with a notice that the configured model is not available, the model has not been installed on the model server; tell your administrator. If a request fails with **Error:** followed by "LLM request failed" or "the model server returned status", the model server did not answer correctly; try again later or ask the administrator.

## Upload failed

The red message starts with **Error:**. Read the rest of it.

- "Request failed with status code 401": your session expired or you are no longer connected. See above.
- "status code 403": the request was refused, either by the installation's policy or by eLabFTW, for example because your API key is read-only or you may not edit this experiment.
- "status code 502": the BenchLens server could not get an answer from eLabFTW. Try again; if it persists, report it.
- "Partial: N ok. Errors: ...": some files were attached and some were not. The selection stays on screen, but those that worked are already in the experiment. Open **Show Attachments**, remove the already uploaded pictures from the selection, and upload the rest.
- "Failed to resolve filename": eLabFTW accepted the file but BenchLens could not find it in the upload list. Check **Show Attachments** before retrying.

## Large images are slow

BenchLens attaches the original file without shrinking it, so a full-resolution photo can be several megabytes. On a weak mobile connection, uploading several at once can be slow, and a very slow request may fail: the BenchLens server applies a 30 second timeout to its requests to eLabFTW, and the error then reads "status code 502". Upload fewer photos at a time. Cropping to the part you need usually makes the file smaller. In a note with many large photos, images load only as you scroll, so the text and the panels are usable at once; opening a closed section starts loading its images. AI answers can also take a while: by default the BenchLens server waits up to 120 seconds for the model, and an administrator can change that.
