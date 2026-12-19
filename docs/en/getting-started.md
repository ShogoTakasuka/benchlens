---
title: Getting started
---

# Getting started

This page takes you from nothing to a working connection: get an API key in eLabFTW, create a BenchLens account, save a server profile, and connect. It also explains how to switch servers, how long a connection lasts, and how to log out.

## Before you start

You need three things.

- The address of your BenchLens installation, which your administrator provides.
- The address (URL) of your eLabFTW server, for example `https://elab.example.org`.
- An API key from your own eLabFTW account (see the next section).

To add an eLabFTW profile on a private network (such as `10.x.x.x` or `192.168.x.x`), the BenchLens administrator must set `PROXY_ALLOWED_HOSTS=http://10.0.0.5:8080` in `.env`, using the server's scheme, host and port, and restart BenchLens. Once it is set, public eLabFTW servers that are not in the list are refused too, so list the public ones you also use.

Your BenchLens account is separate from your eLabFTW account. The BenchLens username and password only protect your saved profiles; they are not your eLabFTW login.

## Get an API key in eLabFTW

1. Sign in to eLabFTW in a browser.
2. Open your user panel.
3. Open the **API keys** tab.
4. Create a new key and give it a recognizable name, such as "BenchLens phone".
5. If eLabFTW offers a read-only option for keys, do not choose it. BenchLens attaches files and edits the experiment body, which needs write access.
6. Copy the key as soon as eLabFTW shows it. You may not be able to display it again.

Treat the key like a password. If you ever lose control of it, delete it on the same API keys page in eLabFTW.

![API key](../media/en/api-key.gif)
![API key](../media/en/api-key.png)

## Create a BenchLens account

1. Open BenchLens and tap **Create Account**.
2. Enter a **Username** (3 to 50 characters) and a **Password** (12 to 100 characters and at most 72 UTF-8 bytes).
3. If **First Profile (Optional)** is shown, you can fill in **Profile Name**, **Server URL** and **API Key**. A profile is saved only when both the server URL and the API key are filled in. You can skip this and add a profile later.
4. Tap **Create Account**.

By default, an administrator has to approve your account. When you see the message that your registration is waiting for approval, wait until it is approved, then tap **Login**. If no approval is needed, you are signed in automatically and land on the **Profiles** screen. Use a password you do not use elsewhere.

If you forget your password, ask a BenchLens administrator to reset it in **Profiles → Manage Users**. Sign in with the one-time passphrase they give you, then set a new password. The reset removes saved eLabFTW profiles and Claude and ChatGPT sign-ins.

If you see a message saying the browser did not keep the session cookie, the installation is served over plain HTTP in a way your browser rejects. Your account was still created; ask your administrator to fix the setting, then use **Login** (not **Create Account**).

## Add a server profile

A profile stores the name, address and API key of one eLabFTW server. You can keep several, for example for different labs.

1. On the **Profiles** screen, tap **+ Add New Profile**.
2. Enter a **Profile Name** (if you leave it empty, a name such as "Profile 1" is used).
3. Enter the **Server URL**. If your administrator has set up shortcuts, buttons with server names appear above the field; tapping one fills in the address.
4. Enter the **API Key**.
5. Tap **Add Profile**.

BenchLens tidies the address for you: it adds `https://` when you leave the scheme out, and removes a trailing slash or a page such as `/login.php`. When you save, BenchLens checks that the address is allowed by the installation, but it does not test your API key. A wrong key is only discovered when you connect.

If the address is refused, a red message explains why. See [Troubleshooting](troubleshooting.md).

## Connect

1. On the **Profiles** screen, find the profile and tap **Connect**. The button shows **Connecting...** for a moment.
2. If the server accepts the key, the **My Experiments** list opens. See [Experiments](experiments.md).

If you are sent back to the **Profiles** screen without a message, the connection was not accepted. Check the server URL and the API key, and see [Troubleshooting](troubleshooting.md).

Once connected, you stay connected when you reload the page or reopen the tab, until your sign-in expires.

![Connect to any eLabFTW server](../media/en/connect.gif)
![Connect to any eLabFTW server](../media/en/connect.png)

## Disconnect or switch profiles

1. On the experiment list, tap **Logout**. Despite its name, this only ends the connection to the eLabFTW server. You stay signed in to BenchLens and return to the **Profiles** screen.
2. Tap **Connect** on another profile.

## Sign-in length and signing in again after 24 hours

Your sign-in lasts 24 hours from the moment you log in, unless your administrator changed the length. It does not extend while you use the app. Each account keeps at most 20 sign-ins at once; if you sign in on more than that, the oldest ones end before their 24 hours. After it ends, the connection also ends, and you must log in again with your username and password and tap **Connect** again. Your profiles are kept.

## Log out of BenchLens

On the **Profiles** screen, tap **Logout**. This ends your BenchLens sign-in and clears images that were held in memory by this browser tab. Use it before handing a shared phone or tablet to someone else.

## Delete a profile or your account

Profile deletion and account changes are described in [Settings](settings.md).
