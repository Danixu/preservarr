"""Helpers for the instance role model.

Roles are stored in ``UserProfile`` but staff and superusers always act as
administrators, so existing deployments keep working without extra setup.
"""

from __future__ import annotations

from .models import UserProfile


def profile_for(user) -> UserProfile:
    """Return the profile of ``user``, creating it when it is missing."""
    profile, _created = UserProfile.objects.get_or_create(user=user)
    return profile


def effective_role(user) -> str:
    if user is None or not getattr(user, "is_authenticated", False):
        return UserProfile.Role.VIEWER
    if user.is_superuser or user.is_staff:
        return UserProfile.Role.ADMIN
    try:
        return user.preservarr_profile.role
    except UserProfile.DoesNotExist:
        return UserProfile.Role.EDITOR


def is_admin(user) -> bool:
    return effective_role(user) == UserProfile.Role.ADMIN


def can_edit(user) -> bool:
    return effective_role(user) in {
        UserProfile.Role.ADMIN,
        UserProfile.Role.EDITOR,
    }


def is_last_admin(user) -> bool:
    """Return whether ``user`` is the only remaining enabled administrator."""
    if not is_admin(user) or not user.is_active:
        return False
    admins = [
        candidate
        for candidate in user.__class__.objects.filter(is_active=True)
        if is_admin(candidate)
    ]
    return len(admins) == 1 and admins[0].pk == user.pk
