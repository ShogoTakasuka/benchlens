"""Show the configured LLMs and their real per-user sign-in states."""
from helpers import assert_clear_of_fixed, open_addons, scroll_scene

FEATURE = "Choose an LLM"


def run(page, lang, ctx):
    page.wait_for_timeout(650)
    open_addons(page, lang)
    picker = page.locator("#llm-choice")
    section = picker.locator("xpath=ancestor::section")
    signed_out = "You have not signed in yet." if lang == "en" else "ログインがまだありません。"
    for provider in ("Claude", "ChatGPT"):
        row = section.get_by_text(provider, exact=True).locator("..")
        row.get_by_text(signed_out, exact=True).wait_for()
        option = picker.locator(f'option[value="{provider.lower()}"]')
        if not option.is_disabled():
            raise AssertionError(f"{provider} should require sign-in")
    ollama = picker.locator('option[value="ollama"]')
    if picker.input_value() != "ollama" or ctx.expected_model not in ollama.text_content():
        raise AssertionError("Expected Ollama with the demo model selected")
    scroll_scene(page, section)
    assert_clear_of_fixed(page)
    section.evaluate("""el => {
        const {top, bottom} = el.getBoundingClientRect();
        if (top < 0 || bottom > innerHeight) throw Error('LLM list does not fit in the capture');
    }""")
    ctx.shot(page)
    page.wait_for_timeout(3900)
