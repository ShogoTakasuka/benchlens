"""Apply owner, tag and category filters and show each resulting list."""
from helpers import assert_clear_of_fixed, scroll_scene, tap, choose
from strings import STRINGS

FEATURE = "Experiment list"


def run(page, lang, ctx):
    en = lang == "en"
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    titles = STRINGS[lang]["experiments"]
    listing = page.locator(".experiment-list")

    def result(numbers):
        for n, title in enumerate(titles, 1):
            listing.get_by_text(title, exact=True).wait_for(state="visible" if n in numbers else "hidden")
            if n in numbers:
                card = listing.get_by_text(title, exact=True).locator("..")
                expected = STRINGS[lang]["categories"][0 if n in (1, 3) else 1]
                card.get_by_text(expected, exact=True).wait_for(state="visible")
                # The last child is the category badge; reject numeric/extra badges too.
                if card.locator(":scope > div").last.inner_text().strip() != expected:
                    raise AssertionError("Card must display the localized category name")
        # This presentation wait also covers the app's 250ms bar transition.
        scroll_scene(page, listing, settle_ms=0)
        page.wait_for_timeout(650)
        assert_clear_of_fixed(page)

    result({1, 2, 3, 4})
    tap(page, button("Show Filters" if en else "フィルターを表示"))
    selects = page.locator("select")  # Dashboard: owner, tag, category, fetch limit
    apply = button("Apply Filters" if en else "フィルターを適用")
    choose(page, selects.nth(0), value="self")
    tap(page, apply)
    result({1, 2})
    choose(page, selects.nth(0), value="all")
    tap(page, apply)
    result({1, 2, 3, 4})
    choose(page, selects.nth(1), label=STRINGS[lang]["tags"][1])
    tap(page, apply)
    result({2, 4})
    # Category filtering and badge names were fixed in benchlens-ui-fixes (2026-12-01).
    # Reset the tag so category filtering must independently change the visible list.
    choose(page, selects.nth(1), value="")
    tap(page, apply)
    result({1, 2, 3, 4})
    choose(page, selects.nth(2), label=STRINGS[lang]["categories"][0])
    tap(page, apply)
    result({1, 3})
    choose(page, selects.nth(2), label=STRINGS[lang]["categories"][1])
    tap(page, apply)
    result({2, 4})
    # Show both selected controls and the two remaining experiments.
    scroll_scene(page, selects.nth(2).locator(".."), settle_ms=0)
    # Category label/selected name and both result cards must fit in the viewport.
    for locator in (selects.nth(2), listing):
        box = locator.bounding_box()
        if box is None or box["y"] < 0 or box["y"] + box["height"] > 844:
            raise AssertionError("Selected category and two results must fit in the PNG")
    ctx.shot(page)  # Settles and checks the PNG once.
    page.wait_for_timeout(1200)
