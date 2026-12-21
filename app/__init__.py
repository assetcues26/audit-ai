"""Asset audit service: compares tagging-time photos with audit-time photos of one asset.

This file must stay importable on old Python versions: it runs the version check before any
module that uses newer syntax is imported, so an old interpreter gets a clear message instead
of a syntax error deep inside the code.
"""

import sys

MIN_PYTHON = (3, 10)

if sys.version_info < MIN_PYTHON:
    raise SystemExit(
        "This service needs Python %d.%d or newer; you are using %d.%d."
        % (MIN_PYTHON[0], MIN_PYTHON[1], sys.version_info[0], sys.version_info[1])
    )
