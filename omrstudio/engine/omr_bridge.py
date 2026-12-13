"""Single entry point to the vendored OMRChecker engine.

OMRChecker's modules import each other as ``src.*``; we put the vendored
folder on ``sys.path`` (or rely on PyInstaller bundling it) and expose the
pieces OMR Studio builds upon: ``Template`` (template.json parsing, bubble
grids, image pre-processors) and the adaptive thresholding of
``ImageInstanceOps``.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path


def _vendor_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / "vendor" / "omrchecker"


_VENDOR = _vendor_dir()
if _VENDOR.exists() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

# OMRChecker calls logging.basicConfig(RichHandler) on import; that is a no-op
# once the root logger has a handler, so make sure one exists first.
if not logging.getLogger().handlers:
    logging.getLogger().addHandler(logging.NullHandler())
logging.getLogger("src.logger").setLevel(logging.WARNING)

from src.defaults import CONFIG_DEFAULTS  # noqa: E402
from src.template import Template  # noqa: E402  (imports the processor manager first: keep this order)
from src.utils.parsing import open_config_with_defaults  # noqa: E402
from src.processors.manager import PROCESSOR_MANAGER  # noqa: E402
from src.processors.builtins import GaussianBlur, Levels, MedianBlur  # noqa: E402
from src.processors.CropOnMarkers import CropOnMarkers  # noqa: E402
from src.processors.CropPage import CropPage  # noqa: E402
from src.processors.FeatureBasedAlignment import FeatureBasedAlignment  # noqa: E402

# OMRChecker discovers pre-processors with pkgutil.walk_packages, which does not see every module
# inside a frozen (PyInstaller) build. Register them explicitly so templates work everywhere.
for _cls in (CropOnMarkers, CropPage, FeatureBasedAlignment, GaussianBlur, Levels, MedianBlur):
    PROCESSOR_MANAGER.processors[_cls.__name__] = _cls
PROCESSOR_MANAGER.processors.pop("ImagePreprocessor", None)

__all__ = ["CONFIG_DEFAULTS", "Template", "load_template", "load_tuning_config"]


def load_tuning_config(folder: Path, overrides: dict | None = None):
    """OMRChecker tuning config: folder/config.json merged over defaults."""
    cfg_path = Path(folder) / "config.json"
    if cfg_path.exists():
        cfg = open_config_with_defaults(cfg_path)
    else:
        from copy import deepcopy

        cfg = deepcopy(CONFIG_DEFAULTS)
    if overrides:
        for section, values in overrides.items():
            for k, v in values.items():
                cfg[section][k] = v
    # Always headless inside the GUI: OMRChecker's debug levels open blocking
    # OpenCV windows / matplotlib plots and write image stacks to disk.
    cfg.outputs.show_image_level = 0
    cfg.outputs.save_image_level = 0
    return cfg


def load_template(folder: Path, processing_size: tuple[int, int] | None = None) -> Template:
    """Build an OMRChecker Template from ``folder/template.json``.

    ``processing_size`` overrides the resize OMRChecker applies before its
    pre-processors (its default 666x820 is tuned for phone photos; scanned
    pages keep more detail at their page size).
    """
    folder = Path(folder)
    template_path = folder / "template.json"
    if not template_path.exists():
        raise FileNotFoundError(f"template.json not found in {folder}")
    overrides = None
    if processing_size:
        overrides = {"dimensions": {"processing_width": int(processing_size[0]),
                                    "processing_height": int(processing_size[1])}}
    cfg = load_tuning_config(folder, overrides)
    return Template(template_path, cfg)


def read_template_json(folder: Path) -> dict:
    with open(Path(folder) / "template.json", encoding="utf-8") as f:
        return json.load(f)
