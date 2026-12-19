"""Login to a pre-created account, add a profile, and connect."""
from helpers import assert_clear_of_fixed, tap
from strings import STRINGS

FEATURE = "Connect to any eLabFTW server"

LABELS = {
    "en": {"login": "Login", "profiles": "Profiles",
           "add_new": "+ Add New Profile", "add": "Add Profile",
           "connect": "Connect", "experiments": "My Experiments"},
    "ja": {"login": "ログイン", "profiles": "プロファイル",
           "add_new": "+ 新しいプロファイルを追加", "add": "プロファイルを追加",
           "connect": "接続", "experiments": "自分の実験"},
}


def run(page, lang, ctx):
    t = LABELS[lang]
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    tap(page, button(t["login"]))
    # Existing labels have no htmlFor: use the real form's input order.
    form = page.locator("form")
    ctx.type(page, form.locator('input[type="text"]').nth(0), "username")
    ctx.secret(page, form.locator('input[type="password"]').nth(0), "password")
    tap(page, form.get_by_role("button", name=t["login"], exact=True))
    page.get_by_role("heading", name=t["profiles"], exact=True).wait_for()
    # handleLogin enters the profile vault.
    page.wait_for_timeout(450)
    assert_clear_of_fixed(page)  # Profiles heading and Logout before opening the form.
    tap(page, button(t["add_new"]))
    # Check every rendered label/control against the fixed band (no Back exception).
    page.locator(".auth-container h2").wait_for(state="visible")
    page.wait_for_timeout(350)
    assert_clear_of_fixed(page)
    form = page.locator("form")
    ctx.type(page, form.locator('input[type="text"]').nth(0), "profile")
    tap(page, button(STRINGS[lang]["preset"]))
    server = form.locator('input[type="text"]').nth(1)
    if server.input_value() != ctx.elab_url:
        raise RuntimeError("Preset does not point to demo eLabFTW")
    ctx.secret(page, form.locator('input[type="password"]'), "api_key")
    tap(page, button(t["add"]))
    page.get_by_role("heading", name=t["profiles"], exact=True).wait_for()
    page.wait_for_timeout(400)
    tap(page, button(t["connect"]))
    page.get_by_role("heading", name=t["experiments"], exact=True).wait_for()
    # Each take has its own language-specific upstream seed.
    for n in range(1, 4):
        page.get_by_text(STRINGS[lang]["experiments"][n - 1], exact=True).wait_for()
    # Return to the top if a form submit was below the fold.
    page.evaluate("window.scrollTo(0, 0)")
    ctx.shot(page)
    page.wait_for_timeout(1200)
