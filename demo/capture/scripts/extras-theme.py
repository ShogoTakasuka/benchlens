"""Show two color presets using the existing Appearance panel."""
from helpers import assert_clear_of_fixed, tap, open_addons, scroll_scene

FEATURE = "Color theming"


def run(page, lang, ctx):
    open_addons(page, lang)
    heading = page.get_by_role("heading", name="Appearance (theme & fonts)" if lang == "en" else "外観（テーマ・フォント）", exact=True).last  # .last: the panel heading, not the addon card title
    # fc-match in the capture environment: Georgia/Helvetica/Verdana resolve
    # to Noto Sans/Serif, so their names do not match their appearance.
    # Yu Gothic/Hiragino Sans/Meiryo resolve to Noto Sans; Noto Sans JP resolves
    # to Noto Sans CJK JP. System already includes Noto Sans JP, so switching
    # the Japanese selector has no visible effect either. Change colors only.
    ocean = page.get_by_role("button", name="Ocean" if lang == "en" else "オーシャン", exact=True)
    sunset = page.get_by_role("button", name="Sunset" if lang == "en" else "サンセット", exact=True)
    # Anchor the actual panel heading, below the AI addon cards, rather than
    # the preset buttons' ancestor (which can leave Enabled under the bar).
    scroll_scene(page, heading)
    page.wait_for_timeout(850)
    assert_clear_of_fixed(page)
    tap(page, ocean)
    page.wait_for_timeout(1000)
    # Applying a theme re-renders the page and the scroll position can move; restore it.
    scroll_scene(page, heading)
    assert_clear_of_fixed(page)
    tap(page, sunset)
    # Keep the preset buttons and color swatches visible after the change.
    scroll_scene(page, heading)
    ctx.shot(page)
    page.wait_for_timeout(1000)
