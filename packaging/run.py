"""PyInstaller entry point (the package's own __main__ uses relative imports)."""

import sys

from music_tagger.main import main

if __name__ == "__main__":
    sys.exit(main())
