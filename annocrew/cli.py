"""`annocrew ...`: the `label-studio` command with annocrew's settings, plus `annocrew demo`."""

import os
import sys


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'annocrew.settings')
    if sys.argv[1:2] == ['demo']:
        from django.core.management import call_command
        from label_studio.server import _setup_env

        _setup_env()
        call_command('migrate', interactive=False, verbosity=0)
        call_command('annocrew_demo', *sys.argv[2:])
        return
    from label_studio.server import main as label_studio_main

    label_studio_main()
