"""Register through the real form and show the default approval screen."""
from helpers import assert_clear_of_fixed, tap

FEATURE = "Account registration"


def run(page, lang, ctx):
    en = lang == "en"
    create = "Create Account" if en else "アカウント作成"
    tap(page, page.get_by_role("button", name=create, exact=True), hold_ms=550)
    heading = page.get_by_role("heading", name=create, exact=True)
    heading.wait_for()
    assert_clear_of_fixed(page)
    form = page.locator("form")
    ctx.type(page, form.locator('input[type="text"]').first, "username")
    ctx.secret(page, form.locator('input[type="password"]').first, "password")
    tap(page, form.get_by_role("button", name=create, exact=True), hold_ms=500)
    pending = ("Registered. Waiting for an administrator to approve your account. You can log in after approval."
               if en else "登録しました。管理する人の確認を待っています。確認されるとログインできます。")
    page.get_by_role("status").filter(has_text=pending).wait_for()
    page.evaluate("window.scrollTo(0, 0)")
    ctx.shot(page)
    page.wait_for_timeout(2000)
