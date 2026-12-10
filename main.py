"""Root entrypoint shim for Render.

The real FastAPI app lives in ``backend/app/main.py`` (variable ``app``).
This shim lets the classic start command work from the repo root:

    uvicorn main:app --host 0.0.0.0 --port $PORT

It adds ``backend/`` to ``sys.path`` (the app imports ``app.…``) and
re-exports ``app``. No business logic lives here.
"""
import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.main import app  # noqa: E402,F401
