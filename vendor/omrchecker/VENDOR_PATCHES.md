# Vendored OMRChecker — local patches

Upstream: https://github.com/Udayraj123/OMRChecker (commit in `UPSTREAM_COMMIT`), `src/` copied without
`src/tests`. Each change is marked in the code with `# OMR Studio patch`.

| File | Change | Why |
|---|---|---|
| `src/utils/interaction.py` | `screeninfo` import and `get_monitors()[0]` wrapped in try/except with a 1920×1080 fallback | A GUI or frozen app must never crash at import time on machines where no monitor is reported |
| `src/utils/file.py` | `load_json`: raise `ValueError` instead of `exit(1)`. `pandas` imported lazily inside the CLI-only `setup_outputs_for_template` | Friendly in-app error messages; keeps pandas out of the app bundle |
| `src/core.py`, `src/utils/image.py` | `matplotlib` imported lazily, only for debug plots | Faster start-up and a smaller bundle; plots are never shown in the GUI |
| `src/processors/CropOnMarkers.py` | Missing marker image raises `FileNotFoundError` instead of `exit(31)` | Friendly error in the GUI |

Nothing in the recognition logic was changed. OMR Studio calls `Template`,
`ImageInstanceOps.apply_preprocessors`, `get_global_threshold` and `get_local_threshold` as-is, and always
runs them headless (`show_image_level = 0`, `save_image_level = 0`).
