"""Photo/AI classifications, shared by capture, import and documentation."""
import argparse

PHOTO_IDS = ('select-reorder', 'take-photo', 'crop', 'caption', 'upload', 'lazy-load',
             'ask-ai', 'ocr', 'compare', 'classify', 'critique', 'ai-output', 'ai-off')
AI_IDS = ('caption', 'ask-ai', 'ocr', 'compare', 'classify', 'critique', 'ai-output', 'ai-off')

# api-key has no photos or AI calls; AI is still enabled for every capture.
ELAB_IDS = ('api-key', 'upload')

STILLS_ONLY_IDS = ('ai-off',)
NO_STILL_IDS = ('lazy-load',)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('photo', 'ai'))
    parser.add_argument('--contains')
    args = parser.parse_args()
    values = PHOTO_IDS if args.kind == 'photo' else AI_IDS
    if args.contains is not None:
        raise SystemExit(0 if args.contains in values else 1)
    print(','.join(values))
