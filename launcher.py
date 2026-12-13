"""Entry point for running from source (`python launcher.py`) and for the PyInstaller build."""
import sys

from omrstudio.app import main

if __name__ == "__main__":
    sys.exit(main())
