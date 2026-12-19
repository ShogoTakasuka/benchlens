"""Toggle the non-AI Appearance panel off and on on the Addons page."""
from helpers import assert_clear_of_fixed, tap, open_addons, scroll_scene

FEATURE = "Addons"


def run(page, lang, ctx):
    en = lang == "en"
    open_addons(page, lang)
    # The immediate card, rather than any AI-dependent checkbox ordering.
    card = page.get_by_text("id: appearance", exact=True).locator("../..")
    toggle = card.get_by_role("checkbox")
    heading = page.get_by_role("heading", name="Appearance (theme & fonts)" if en else "外観（テーマ・フォント）", exact=True)
    heading.wait_for()
    scroll_scene(page, card, settle_ms=0)
    page.wait_for_timeout(1100)
    assert_clear_of_fixed(page)
    tap(page, toggle)
    heading.wait_for(state="hidden")
    if toggle.is_checked():
        raise AssertionError("Appearance must be disabled for the PNG")
    # Removing the panel can clamp scrollY; reframe the unchecked card for PNG.
    scroll_scene(page, card, settle_ms=0)
    ctx.shot(page)
    page.wait_for_timeout(1400)
    tap(page, toggle)
    heading.wait_for()
    scroll_scene(page, card, settle_ms=0)
    page.wait_for_timeout(1700)
    assert_clear_of_fixed(page)
