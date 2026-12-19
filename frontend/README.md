# Frontend (React + Vite)

The mobile UI of BenchLens (for eLabFTW). See the [root README](../README.md) for the
project overview, features, and configuration.

## Development

```bash
npm install
npm run dev    # dev server on http://localhost:5173, proxies /api to :8081
npm run build  # production build into dist/, served by the FastAPI backend
```

## Layout

- `src/components/` : screens and UI parts (Auth, Dashboard, Uploader,
  BodyPlacer, ImageQA, ImageOCR, ...)
- `src/api/` : eLabFTW / backend API client
- `src/addons/` : optional add-on panels and their registry
  (see `src/addons/README.md` for how to add one)
- `src/constants/` : language (EN/JA) resources and shared constants
- `src/utils/` : helpers
