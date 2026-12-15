"""Serve the bundled administrative frontend in the deployment image."""

from starlette.staticfiles import StaticFiles

from ajazz_workbench.main import api, app as app

api.mount("/admin", StaticFiles(directory="/app/admin-site", html=True), name="admin-web")
