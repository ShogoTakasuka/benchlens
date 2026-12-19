"""Show the language toggle from the take's initial language to the other."""
from helpers import assert_clear_of_fixed, tap

FEATURE = "English/Japanese UI toggle"


def run(page, lang, ctx):
    page.get_by_role("heading", name="My Experiments" if lang == "en" else "自分の実験", exact=True).wait_for()
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(2100)
    assert_clear_of_fixed(page)
    tap(page, page.get_by_role("button", name="日本語" if lang == "en" else "EN", exact=True))
    page.get_by_role("heading", name="自分の実験" if lang == "en" else "My Experiments", exact=True).wait_for()
    page.evaluate("window.scrollTo(0, 0)")
    ctx.shot(page)
    page.wait_for_timeout(2800)
