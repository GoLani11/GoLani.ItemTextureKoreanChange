"""Read-only SPT asset tooling."""

import sys
from pathlib import Path

# Keep installed packages first. The optional local pip --target directory
# also contains the transitive dependencies of jsonschema and fontTools.
_deps = Path(__file__).resolve().parents[1] / "work" / ".phase1-deps"
if _deps.is_dir() and str(_deps) not in sys.path:
    sys.path.append(str(_deps))
