/**
 * Placement after the note body was renewed.
 *
 * A placement of mode 'pick' holds a target chosen by tapping in a preview of
 * one specific body. If the body text is now different, that target may point
 * somewhere else, so it is dropped and the placement goes back to "no position
 * chosen" ({ mode: 'pick', target: null }). 'image' and 'end' do not depend on
 * the body text and are returned unchanged, as is a pick with no target.
 * Returns the same object when nothing changes.
 */
export function placementAfterBodyChange(placement, prevBody, nextBody) {
    if (!placement || placement.mode !== 'pick' || !placement.target) return placement;
    if (prevBody === nextBody) return placement;
    return { mode: 'pick', target: null };
}
