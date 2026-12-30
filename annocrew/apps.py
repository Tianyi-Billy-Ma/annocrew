from django.apps import AppConfig


class AnnocrewConfig(AppConfig):
    name = 'annocrew'
    default = True
    default_auto_field = 'django.db.models.AutoField'

    def ready(self):
        from annocrew import patches

        patches.apply()


class TablesOnlyConfig(AnnocrewConfig):
    """For tests: annocrew's tables without any of its behaviour (the add-on switched off)."""

    default = False

    def ready(self):
        pass
