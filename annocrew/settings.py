"""Django settings: upstream Label Studio settings plus annocrew.

Use with DJANGO_SETTINGS_MODULE=annocrew.settings (the `annocrew` command sets it).
Everything here goes through settings upstream already reads; the one patch is in patches.py.
"""

import os
import sys

import label_studio

# upstream imports its apps as top-level modules (core, tasks, ...), as label_studio/server.py does
sys.path.insert(0, os.path.dirname(label_studio.__file__))

# base first: upstream's settings file reads django.conf.settings while it loads, which then
# resolves to this partly-loaded module
from core.settings.base import *  # noqa: E402,F401,F403
from core.settings.label_studio import *  # noqa: E402,F401,F403

INSTALLED_APPS += ['annocrew']  # noqa: F405
MIDDLEWARE += ['annocrew.middleware.AnnotatorGate', 'annocrew.middleware.ManagerLink']  # noqa: F405
ROOT_URLCONF = 'annocrew.urls'
TASK_MIXIN = 'annocrew.mixins.TaskMixin'
ANNOTATION_MIXIN = 'annocrew.mixins.AnnotationMixin'
DATA_MANAGER_CHECK_ACTION_PERMISSION = 'annocrew.mixins.check_action_permission'
