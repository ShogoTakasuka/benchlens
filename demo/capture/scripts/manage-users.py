"""Approve a demo registration and create an account as the administrator."""
import json
import re

from helpers import assert_clear_of_fixed, scroll_scene, tap
from strings import STRINGS

FEATURE = "Manage Users"
DUMMY_PASSPHRASE = "DEMO-ONLY-NOT-A-PASSPHRASE"


def setup(context, lang, ctx):
    # MutationObserver runs before paint. Keep the generated value out of GIF,
    # PNG and local debug screenshots, including the very first result frame.
    context.add_init_script("""(() => {
        const dummy = """ + json.dumps(DUMMY_PASSPHRASE) + """;
        const redact = () => {
            for (const code of document.querySelectorAll('.auth-container section[aria-labelledby="create-user-heading"] code')) {
                if (code.textContent !== dummy) code.textContent = dummy;
            }
        };
        new MutationObserver(redact).observe(document, {
            subtree: true, childList: true, characterData: true
        });
    })();""")


def run(page, lang, ctx):
    en = lang == "en"
    manage = "Manage Users" if en else "利用者の管理"
    page.get_by_role("heading", name="Profiles" if en else "プロファイル", exact=True).wait_for()
    tap(page, page.get_by_role("button", name=re.compile(r"^" + re.escape(manage))), hold_ms=450)
    pending = page.locator('section[aria-labelledby="pending-users-heading"]')
    users = page.locator('section[aria-labelledby="users-heading"]')
    username = STRINGS[lang]["username"]
    pending.get_by_text(username, exact=True).wait_for()
    scroll_scene(page, pending)
    assert_clear_of_fixed(page)
    tap(page, pending.get_by_role("button", name="Approve" if en else "確認する", exact=True), hold_ms=650)
    pending.get_by_text(username, exact=True).wait_for(state="hidden")
    active_user = users.get_by_text(username, exact=True).locator("..")
    active_user.get_by_text("User · Active" if en else "利用者 · 使える", exact=True).wait_for()
    page.wait_for_timeout(1000)

    create = page.locator('section[aria-labelledby="create-user-heading"]')
    scroll_scene(page, create)
    ctx.type(page, create.locator("#managed-username"), "new_username")
    tap(page, create.get_by_role("button", name="Create" if en else "作る", exact=True), hold_ms=450)
    issued = create.get_by_role("status")
    issued.get_by_text(DUMMY_PASSPHRASE, exact=True).wait_for()
    users.get_by_text(STRINGS[lang]["new_username"], exact=True).wait_for()
    scroll_scene(page, issued)
    ctx.shot(page)
    page.wait_for_timeout(1700)
