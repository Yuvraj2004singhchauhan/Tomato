import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

User = get_user_model()


class Command(BaseCommand):
    help = "Create or update an admin user from ADMIN_EMAIL and ADMIN_PASSWORD."

    def add_arguments(self, parser):
        parser.add_argument("--email", default=os.environ.get("ADMIN_EMAIL", "admin@tomato.local"))
        parser.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD", "admin12345"))
        parser.add_argument("--name", default="Tomato Admin")

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        password = options["password"]
        user, created = User.objects.get_or_create(
            username=email, defaults={"email": email, "role": "admin", "name": options["name"]}
        )
        user.role = "admin"
        user.is_staff = True
        user.is_superuser = True
        user.set_password(password)
        user.save()
        self.stdout.write(self.style.SUCCESS(f"{'Created' if created else 'Updated'} admin {email}"))
