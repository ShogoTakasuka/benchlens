---
title: Experiments
---

# Experiments

After you connect, BenchLens shows a list of recent experiments from your eLabFTW server. This page explains how to read the list, narrow it down with filters, open an experiment, and reload it.

## The experiment list

The screen is titled **My Experiments**. The title is the same even when the list contains other people's experiments; what you see depends on the filter described below. Each entry is a card showing:

- the date of the experiment,
- the title,
- the experiment ID (**ID:** followed by a number),
- the category, when the experiment has one.

The list is read from eLabFTW sorted by date, newest first. By default BenchLens loads the 100 most recent experiments.

While the list is loading you see **Loading...**. If nothing comes back you see **No experiments found.** See [Troubleshooting](troubleshooting.md) if you expected to see experiments.

## Open an experiment

Tap a card. BenchLens opens the experiment screen, titled **Add Images to:** followed by the experiment title. From there you can add photos ([Capture and upload](capture-upload.md)), place placeholders and notes ([Placing images in the body](placement.md)) and use AI panels ([AI features](ai-features.md)).

To come back to the list, tap **← Back to List** at the top of the experiment screen.

## Filter the list

Filters narrow down the experiments that were already loaded.

1. Tap **Show Filters**. The button changes to **Hide Filters**. A small number on the button tells you how many filters are active.
2. Set any of the following:
   - **Owner**: choose **All (viewable)** to see every experiment your account can view, or **My experiments only** to see your own.
   - **Tag**: choose one of the tags of your team, or **All tags**. This selector appears only if your team has tags.
   - **Category**: choose a category, or **All categories**. This selector appears only if your team has categories.
3. Tap **Apply Filters**. The list updates.
4. To remove all filters, tap **Clear**.

Changing a selector does nothing until you tap **Apply Filters**. You can combine the three filters; an experiment must match all of them to be shown.

![Experiment list](../media/en/experiments.gif)
![Experiment list](../media/en/experiments.png)

## Fetch limit and reloading

Because filters work on the loaded experiments, an old experiment that is not among the loaded ones cannot appear even if it matches. To reach further back, enlarge the number of loaded experiments.

1. Open the filter panel with **Show Filters**.
2. In the field labeled **Fetch Limit (loaded: N)**, where N is the number currently loaded, choose 50, 100, 200, 500 or 1000.
3. Tap **Reload**.

**Reload** fetches the list again from eLabFTW and also resets the filters to their defaults. Use it as well when someone added or changed an experiment in eLabFTW while the list was open, since the list does not update by itself.

Going into an experiment and returning with **← Back to List** also reloads the list. In that case the fetch limit returns to 100 and the filters are reset.

## When the list is empty

An empty list can mean that there are no experiments, that your filters exclude everything, or that the list could not be fetched. Tap **Clear** first. If the list is still empty, tap **Reload**. If it stays empty or you were returned to the **Profiles** screen, see [Troubleshooting](troubleshooting.md).

## Disconnecting

The **Logout** button at the top of the list ends the connection to the eLabFTW server and returns you to the **Profiles** screen, where you can connect to another server. It does not sign you out of BenchLens. See [Getting started](getting-started.md).
