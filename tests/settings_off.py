"""Plain Label Studio Community plus annocrew's tables only: what the isolation tests compare against."""

import os
import sys

import label_studio

sys.path.insert(0, os.path.dirname(label_studio.__file__))

# base first: upstream's settings file reads django.conf.settings while it loads, which then
# resolves to this partly-loaded module
from core.settings.base import *  # noqa: E402,F401,F403
from core.settings.label_studio import *  # noqa: E402,F401,F403

INSTALLED_APPS += ['annocrew.apps.TablesOnlyConfig']  # noqa: F405
