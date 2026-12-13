# Third-party notices

| Component | Use | Licence |
|---|---|---|
| [OMRChecker](https://github.com/Udayraj123/OMRChecker) (vendored in `vendor/omrchecker`) | Template format, pre-processors, bubble thresholding | MIT — © 2024-present Udayraj Deshmukh and contributors (see `vendor/omrchecker/LICENSE`) |
| [PySide6 / Qt 6](https://www.qt.io/qt-for-python) | User interface, PDF writer, printing | LGPL-3.0 |
| [OpenCV](https://opencv.org) (`opencv-python`) | Image processing | Apache-2.0 |
| [NumPy](https://numpy.org) | Arrays | BSD-3-Clause |
| [PyMuPDF](https://pymupdf.readthedocs.io) | Reading PDF scans | AGPL-3.0 or commercial (Artifex) |
| [openpyxl](https://openpyxl.readthedocs.io) | Excel export / import | MIT |
| [QtAwesome](https://github.com/spyder-ide/qtawesome) + Material Design Icons | Icons | MIT / Apache-2.0 (icons) |
| [pywin32](https://github.com/mhammond/pywin32) | WIA scanner access | PSF |
| [Pillow](https://python-pillow.org) | Icon generation | MIT-CMU (HPND) |
| jsonschema, dotmap, deepmerge, rich, screeninfo | Dependencies of OMRChecker | MIT |

**Note on PyMuPDF:** PyMuPDF is AGPL-3.0 licensed. Using OMR Studio inside your school is not affected.
If you **distribute** OMR Studio to others (for example selling or publishing the installer), you must
either comply with the AGPL (make the corresponding source available) or obtain a commercial PyMuPDF
licence. Another option is to replace PDF import with a permissively licensed renderer such as `pypdfium2`.
