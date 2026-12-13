from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.core.models import ApiKey


class Command(BaseCommand):
    help = "Create (or show) an API key for the Preservarr API."

    def add_arguments(self, parser):
        parser.add_argument("name", help="Human readable name for the key.")
        parser.add_argument("--key", help="Use a specific key instead of a random one.")
        parser.add_argument(
            "--user",
            help="Username to associate with the key (used for auditing).",
        )
        parser.add_argument(
            "--scope",
            choices=ApiKey.Scope.values,
            default=ApiKey.Scope.ADMIN,
            help="Permissions granted by the key (default: admin).",
        )
        parser.add_argument(
            "--expires-days",
            type=int,
            help="Expire the key after this many days.",
        )

    def handle(self, *args, **options):
        user = None
        if options["user"]:
            User = get_user_model()
            try:
                user = User.objects.get(username=options["user"])
            except User.DoesNotExist as exc:
                raise CommandError(f"User not found: {options['user']}") from exc

        lookup = {"name": options["name"]}
        defaults = {
            "user": user,
            "enabled": True,
            "scopes": [options["scope"]],
            "expires_at": (
                timezone.now() + timedelta(days=options["expires_days"])
                if options.get("expires_days")
                else None
            ),
        }
        if options["key"]:
            defaults["key"] = options["key"]

        api_key, created = ApiKey.objects.update_or_create(
            **lookup, defaults=defaults
        )
        action = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(f"{action} API key “{api_key.name}”."))
        self.stdout.write(f"  X-Api-Key: {api_key.key}")
        self.stdout.write(f"  Scope: {options['scope']}")
