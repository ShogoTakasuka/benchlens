"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    open_experiment, preview, scene, select_photos
)

FEATURE = "AI features are opt-in"
STILLS_ONLY = True

def run(page, lang, ctx):
    ctx.use_ai()
    for origin, name in ((ctx.url_noai, "disabled"), (ctx.url, "enabled")):
        page.goto(origin + "/", wait_until="domcontentloaded")
        open_experiment(page, lang, ctx)
        select_photos(page, ctx, ["P3"])
        # Status is fetched by the app; never infer 'disabled' from a race.
        response = page.request.get(origin + '/api/llm/status')
        if not response.ok or bool(response.json().get('enabled')) != (name == 'enabled'):
            raise RuntimeError("AI status does not match requested deployment")
        short = page.get_by_title("AI: short comment (1-2 sentences)" if lang == "en" else "AI: 短いコメント（1〜2文）", exact=True)
        short.wait_for(state="visible" if name == "enabled" else "hidden")
        scene(page, preview(page), ms=650)
        ctx.shot(page, name=name)
