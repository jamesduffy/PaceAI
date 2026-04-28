# Backwards compatibility — imports from config.settings resolve to development settings.
# The settings package (config/settings/) is the canonical location.
# manage.py uses config.settings.development; wsgi.py uses config.settings.production.
from config.settings.development import *  # noqa: F401,F403
