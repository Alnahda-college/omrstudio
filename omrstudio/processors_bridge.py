"""Run single OMRChecker pre-processors outside a template (used by the template editor)."""
from __future__ import annotations


class _Ops:
    def __init__(self):
        from .engine.omr_bridge import CONFIG_DEFAULTS

        self.tuning_config = CONFIG_DEFAULTS

    def append_save_img(self, *_a, **_k):
        pass


def crop_page(gray):
    """OMRChecker's CropPage: find the paper's edges and flatten it. Returns None if not found."""
    from .engine import omr_bridge  # noqa: F401  (puts OMRChecker on sys.path)
    from src.processors.CropPage import CropPage

    try:
        return CropPage(options={"morphKernel": [10, 10]}, relative_dir=".", image_instance_ops=_Ops()).apply_filter(
            gray, "reference")
    except Exception:
        return None
