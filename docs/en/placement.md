---
title: Placing images in the body
---

# Placing images in the body

The placement editor lets you decide exactly where pictures and short text notes will go in an experiment body, by tapping on a preview of the note. You can place `[imageNN]` placeholders, which a later upload turns into real images, and you can insert plain text notes. This works between blocks, inside table cells, and inside collapsible sections at any depth.

## Open the editor

1. Open an experiment. See [Experiments](experiments.md).
2. Scroll to the row of buttons below the upload area and tap **Place Images & Text**. The button changes to **Close Placement**.
3. The panel titled **Image & Text Placement** opens with a preview of the note.

The preview shows each block of the note. Between blocks you see dashed buttons. In a table, each cell has its own insertion points. Nothing is written to eLabFTW until you tap **Save**.

## Insert an image placeholder

Image mode is the default. The **Image** and **Text** buttons above the preview switch between the two modes.

1. Make sure **Image** is selected. A colored bar at the top of the preview shows the next number, for example **Next: [image03]**. The number is one higher than the largest `[imageNN]` already in the note.
2. Tap a dashed button labeled **＋ Insert image here** where you want a picture. A chip such as `[image03]` appears at that spot.
3. Repeat for more positions. Each new placeholder gets the next number.
4. To undo one, tap the small × on its chip.

A placeholder is not an image yet. After you save, go to the upload area, select your pictures and tap **Upload & Insert**. The pictures replace the placeholders from the lowest number upward. See [Capture and upload](capture-upload.md).

## Insert a text note

1. Tap **Text** above the preview. The dashed buttons now read **＋ Insert text here**.
2. Tap the position where the note should go. A box titled **Insert text** opens.
3. Type the text in the box. Its hint reads "Enter the text to insert".
4. Choose a style: **Plain paragraph**, **Caption (small)** or **Framed note**.
5. Tap **Add**, or **Cancel** to drop it.

A chip with a memo icon and the first characters of the text appears at the position. You can add placeholders and text notes in the same session by switching modes. Line breaks you type are kept.

![In-body placement](../media/en/placement.gif)
![In-body placement](../media/en/placement.png)

## Tables

An empty table cell is one single tap target, drawn with a ＋ sign. A cell that already holds content is divided into thin ＋ bars before, between and after its contents, so you can place something above, below or between what the cell already holds. Cells that hold chips are highlighted and show them.

## Collapsible sections

Collapsible sections (eLabFTW accordions) start closed in the preview, just as in eLabFTW. Tap a section heading to open it and reveal insertion points inside. Sections inside other sections, and sections inside table cells, work the same way, at any depth. Opening or closing a section in the preview is for display only; it does not change the note.

## Save

1. Check the chips. **Reset** clears all chips you have not saved.
2. Tap **Save (N to insert)**, where N is the number of chips. While working it shows **Saving...**.
3. When it finishes, the note reloads and the chips are gone, because the placeholders and text notes are now part of the body.

The **Save** button stays disabled until there is at least one chip. If saving fails, an error banner reading "Error: Failed to save placeholders: …" appears under the upload button.

Placeholders are saved as separate paragraphs containing only `[image03]` and so on. Text notes are saved as ordinary formatted text with fixed colors, so they look the same inside eLabFTW.

## Tips

- If the note is empty, a hint tells you to use the button below to insert at the top.
- The editor works on the version of the note that was loaded when you opened the experiment screen. If you or a colleague edited the same experiment in eLabFTW in the meantime, go back to the list and open the experiment again before you save, so that the newer text is not overwritten.
- If images in the preview are blank at first, scroll them into view. They download only when visible, and not at all while hidden inside a closed section.
- The same position picker is used by the AI panels to let you choose where an answer goes. See [AI features](ai-features.md).
