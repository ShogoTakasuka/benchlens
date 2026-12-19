"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    compare
)

FEATURE = "Compare"

def run(page, lang, ctx):
    compare(page, lang, ctx, "compare", compact=True)
