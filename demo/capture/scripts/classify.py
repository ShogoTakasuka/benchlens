"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    compare
)

FEATURE = "Classify"

def run(page, lang, ctx):
    compare(page, lang, ctx, "classify", compact=True)
