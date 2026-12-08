from django.db import models


class QualityProfile(models.Model):
    """Preferences used when deciding which ROM release to grab."""

    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    preferred_regions = models.JSONField(
        default=list,
        blank=True,
        help_text='JSON list of preferred regions, e.g. ["usa", "world"].',
    )
    preferred_formats = models.JSONField(
        default=list,
        blank=True,
        help_text='JSON list of preferred dump groups, e.g. ["no-intro", "redump"].',
    )
    preferred_revisions = models.JSONField(
        default=list,
        blank=True,
        help_text='JSON list of revision preferences, e.g. ["rev1", "rev2"].',
    )
    upgrade_allowed = models.BooleanField(
        default=True,
        help_text="Allow replacing an existing file with a better release.",
    )
    cutoff = models.CharField(
        max_length=50,
        blank=True,
        help_text="Stop upgrading once this format is reached.",
    )
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_default", "name"]
        verbose_name = "quality profile"
        verbose_name_plural = "quality profiles"

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if self.is_default:
            QualityProfile.objects.exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)
