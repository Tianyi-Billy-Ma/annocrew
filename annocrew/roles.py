def is_manager(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    cached = getattr(user, '_annocrew_is_manager', None)
    if cached is None:
        from annocrew.models import Manager

        org = user.active_organization
        cached = bool(
            user.is_superuser
            or (org is not None and org.created_by_id == user.id)
            or Manager.objects.filter(user=user).exists()
        )
        user._annocrew_is_manager = cached
    return cached


def is_annotator(user):
    """Authenticated and not a manager: sees only assigned tasks and only their own annotations."""
    return getattr(user, 'is_authenticated', False) and not is_manager(user)


def visible_tasks(queryset, user):
    """Tasks of `queryset` that `user` may see."""
    if is_annotator(user):
        return queryset.filter(annocrew_assignments__user=user)
    return queryset
