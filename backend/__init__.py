"""Backend package marker.

Exists so the app can also be imported as ``backend.app.main:app`` when
Render's Root Directory is the repo root (see render.yaml). The canonical
import path remains ``app.main:app`` when Root Directory is ``backend/``.
"""
