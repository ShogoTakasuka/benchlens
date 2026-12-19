"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    compare
)

FEATURE = "Critique"

def run(page, lang, ctx):
    compare(page, lang, ctx, "critique", compact=True)
