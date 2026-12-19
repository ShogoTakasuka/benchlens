---
title: Capture and upload
---

# Capture and upload

This page covers the main task: choosing photos, preparing them, and attaching them to an experiment. You will select or take photos, put them in order, optionally crop them and add captions, and then upload them. The images are inserted into the body of the experiment.

## Select or take photos

1. Open an experiment from the list. See [Experiments](experiments.md).
2. Tap **Select Images** to choose pictures from your gallery or files. You can pick several at once.
3. Or tap **Take Photo** to open the camera and take one picture.
4. Repeat as often as you like. Each new picture is added to the end of the current selection.

Once you have selected pictures, a panel shows **Selected: N image(s)** and a thumbnail for each picture, with the file name below it. **Clear All** removes every selected picture from the screen. Nothing is uploaded yet.

![Take a photo](../media/en/take-photo.gif)
![Take a photo](../media/en/take-photo.png)

## Reorder and remove

Each thumbnail has a few small controls.

- A round badge in the top left shows the order number (tooltip **Order**). Pictures are uploaded in this order.
- The two buttons at the bottom left, ◀ and ▶, move the picture one position earlier (**Move earlier**) or later (**Move later**). The first picture cannot move earlier and the last cannot move later. The comment you typed for a picture moves with it.
- The red × button at the top right (**Remove**) removes that picture from the selection.
- The **EDIT** button at the bottom right opens the cropper (tooltip **Crop/Edit**).

![Select and reorder](../media/en/select-reorder.gif)
![Select and reorder](../media/en/select-reorder.png)

## Crop and rotate

Cropping is the only step in BenchLens that re-encodes a picture. If you never use **EDIT** on a picture, the original file is attached to the experiment unchanged, with no resizing or recompression.

1. Tap **EDIT** on a thumbnail. A full-screen cropper opens.
2. Drag the crop box or its edges. The box starts as 80 percent of the picture, so if you want to keep the whole picture, drag the edges out to the borders.
3. Optionally choose an aspect ratio from the row of chips: **Free**, **Original**, **Square**, **9:16**, **4:5**, **5:7**, **3:4**, **3:5**, **2:3**. The ↹ button switches a fixed ratio between portrait and landscape.
4. Optionally tap ↻ to rotate the picture by 90 degrees clockwise. The whole picture is kept when it rotates.
5. Tap **Done** to apply, or **Cancel** to leave the picture as it was.

The cropper's buttons are always shown in English. A cropped or rotated picture is saved as a JPEG (high quality) and keeps the original file name. Choosing **Done** always re-encodes, even if you did not move the box.

![Crop](../media/en/crop.gif)
![Crop](../media/en/crop.png)

## Captions

Each picture has a text box labeled **Comment (optional)**. Whatever you type becomes a caption below the image in the experiment body.

### Write a caption yourself

Tap the box under the thumbnail and type. Line breaks are kept.

### Draft a caption with AI

When your administrator has enabled an AI model and it is reachable, two extra buttons appear under each comment box: **Short** (one or two sentences) and **Long** (a more detailed description). Tap one, wait for the dots to finish, and the draft appears in the comment box, where you can edit it. The picture is sent to the model when you tap the button; see [AI features](ai-features.md). If the **Ask AI about Images** panel is switched off on the Add-ons page, these buttons are hidden as well. See [Settings](settings.md).

![Captions (gemma3:12b)](../media/en/caption.gif)
![Captions (gemma3:12b)](../media/en/caption.png)

## Display size

The **Image Size Settings** block sets how large the pictures appear in the experiment body.

- **Keep aspect ratio** is on by default. Then only **Height:** is used, in pixels (default 256, allowed 50 to 2000), and the width follows automatically.
- Turn it off to set **Width:** and **Height:** separately.

A line under the fields reminds you that this is the display size in the note and that the uploaded file is not resized. The setting is applied as a CSS size on the inserted image tag; the attached file itself keeps its full resolution.

## Upload

Tap **Upload & Insert**. The button shows **Uploading N images...** while the pictures are sent one by one in the order shown. When everything succeeds you see **Success! Images added.**, the selection is cleared, and the note is reloaded.

If a picture fails, you see an error that begins with **Error:**. When only some pictures failed, the message starts with "Partial:" and lists the file names that failed. The selection stays on screen, but the pictures that succeeded are already attached and inserted. Check **Show Attachments** before you try again, so you do not upload them twice.

![Image capture and upload](../media/en/upload.gif)
![Image capture and upload](../media/en/upload.png)
![eLabFTW screen: the uploaded images in the note body](../media/en/upload-elabftw.png)

## What appears in the experiment body

For each uploaded picture BenchLens decides where to put it, in this order.

1. If the body contains placeholders of the form `[image01]`, `[image02]` and so on, the lowest-numbered placeholder is replaced by the picture. Pictures fill the placeholders in ascending number order. You can create placeholders with the placement editor ([Placing images in the body](placement.md)) or type them yourself in eLabFTW.
2. If there is no such placeholder but the body contains an empty pair of square brackets, the first pair is replaced.
3. Otherwise the picture is added as a new paragraph at the end of the body.

When the placeholder is inside a table cell, the picture is shown as a block and BenchLens also adjusts the width and height settings of that table and cell so that the picture fits.

If you wrote a comment, it is added as a small caption line directly below the image. Pictures outside table cells sit next to each other when they fit on a line.

Afterwards, use **Show Note Content** to read the note on the phone. The slider there zooms the view from 100 to 300 percent. **Show Attachments** displays all image attachments of the experiment. Both views load images only when they scroll into view.

![Fast on image-heavy notes](../media/en/lazy-load.gif)
