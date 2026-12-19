---
title: BenchLens overview
---

# BenchLens overview

BenchLens is a smartphone-first web app for getting bench notes into eLabFTW. You photograph handwritten notes, labels or instrument screens, review the pictures, and register them in an existing experiment. This page explains what the app does, what it deliberately does not do, and which screens you will meet.

## What BenchLens is

BenchLens is an independent client for eLabFTW. It contains no eLabFTW code and talks to your eLabFTW server only through the public REST API (api/v2). You open BenchLens in the browser of your phone or computer, sign in to BenchLens, and connect it to your eLabFTW server with a server URL and an API key that you store in a profile.

Your eLabFTW API key is encrypted on the BenchLens server and is never sent to your browser. Each request to eLabFTW is made by the BenchLens server on your behalf, and the key is attached there. See [Getting started](getting-started.md) for the first-time setup.

## What BenchLens does

- Lists recent experiments and lets you filter them. See [Experiments](experiments.md).
- Lets you select photos or take them with the camera, put them in order, crop them, add captions, and attach them to an experiment. The images are inserted into the experiment body. See [Capture and upload](capture-upload.md).
- Lets you put `[imageNN]` placeholders and short text notes at exact positions in the experiment body, including table cells and collapsible sections. See [Placing images in the body](placement.md).
- Optionally, when your administrator has enabled a vision model, lets you ask questions about images, read handwritten notes (OCR), and compare, classify or critique images. See [AI features](ai-features.md).
- Lets you switch between English and Japanese, change colors and fonts, and turn optional panels on or off. See [Settings](settings.md).

## What BenchLens does not do

- It does not change anything in eLabFTW except what you save. The only changes it can make are attaching image files to an experiment and updating the body text of an experiment. It does not delete experiments, attachments or tags, and it does not change an experiment's title, date, category or tags.
- It does not create new experiments. You choose an existing experiment from the list.
- It does not talk to any service other than your eLabFTW server and, only if your administrator enabled it and you press an AI button, the configured model server.
- It does not send photos anywhere in the background. Photos go to a model server only when you explicitly use an AI feature.

## Screens at a glance

BenchLens has a small number of screens.

### Sign-in and Profiles

When you are not signed in, you see the title **BenchLens** with the buttons **Login** and **Create Account**. After you sign in, the **Profiles** screen lists your saved eLabFTW servers, each with **Connect** and **Delete** buttons, plus **+ Add New Profile** and **Edit Account**. See [Getting started](getting-started.md).

### Experiment list

After you connect, the **My Experiments** screen shows recent experiments, newest first, with a filter panel behind **Show Filters**. Tap an experiment to open it. See [Experiments](experiments.md).

### Experiment screen

The screen titled **Add Images to:** followed by the experiment title is where most work happens. At the top are **Select Images** and **Take Photo**. At the bottom are buttons that open panels: **Show Note Content**, **Show Attachments**, **Place Images & Text**, and, if AI is available, **Ask AI about Images**, **OCR Note to Experiment** and **Compare / Classify / Critique**. See [Capture and upload](capture-upload.md), [Placing images in the body](placement.md) and [AI features](ai-features.md).

### Add-ons page

The puzzle-piece button at the top right opens the **Addons** page, where you turn panels on or off and change the look of the app. It is available on the experiment list and on the experiment screen. See [Settings](settings.md).

## Conventions in this manual

Button and label names are written in bold exactly as they appear in the English interface. Some buttons also carry a small icon, such as a folder or a camera; this manual quotes only the text. The **EN** and **日本語** switch at the top right is always visible, and a Japanese version of this manual is available. On a phone, the top-right buttons slide out of the way while you scroll down and return when you scroll up.

If something does not work as described, see [Troubleshooting](troubleshooting.md).
