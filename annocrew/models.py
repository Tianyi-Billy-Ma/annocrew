from django.conf import settings
from django.db import models


class Manager(models.Model):
    """A user who may see and manage everything. Everyone else in the organization is an annotator,
    except the organization's creator and superusers, who are always managers."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='annocrew_manager')


class Assignment(models.Model):
    task = models.ForeignKey('tasks.Task', on_delete=models.CASCADE, related_name='annocrew_assignments')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='annocrew_assignments')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('task', 'user')]
