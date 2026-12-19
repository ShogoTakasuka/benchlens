"""Delete a prepared profile, then delete its account; accept native dialogs."""
from helpers import assert_clear_of_fixed, scroll_scene, tap

FEATURE = "Delete profile and account"


def run(page, lang, ctx):
    en = lang == "en"
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    page.get_by_role("heading", name="Profiles" if en else "プロファイル", exact=True).wait_for()
    if page.get_by_role("button", name="Manage Users" if en else "利用者の管理").count():
        raise AssertionError("Deletion must be filmed with an ordinary user")
    page.on("dialog", lambda dialog: dialog.accept())
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(650)
    assert_clear_of_fixed(page)
    tap(page, button("Delete" if en else "削除"), hold_ms=700)
    page.get_by_text("No profiles yet. Add one to get started." if en else
                     "プロファイルがまだありません。追加して始めましょう。", exact=True).wait_for()
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(700)
    assert_clear_of_fixed(page)
    tap(page, button("Edit Account" if en else "アカウント編集"))
    ctx.secret(page, page.locator('form input[type="password"]').nth(1), "password")
    delete = button("Delete Account" if en else "アカウント削除")
    page.wait_for_function("() => [...document.querySelectorAll('button')].some(b => /^(Delete Account|アカウント削除)$/.test(b.textContent.trim()) && !b.disabled)")
    scroll_scene(page, page.get_by_role("heading", name="Edit Account" if en else "アカウント編集", exact=True), settle_ms=0)
    # Short Edit Account screens use the shared Back/戻る exception only when unscrollable.
    ctx.shot(page)  # Danger Zone, masked current password filled, enabled red button.
    page.wait_for_timeout(1000)
    tap(page, delete, hold_ms=700)
    button("Login" if en else "ログイン").wait_for()
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(1150)
    assert_clear_of_fixed(page)
