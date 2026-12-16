"""Fill an empty database with test data: python manage.py seed_all 10."""

from time import perf_counter
from typing import Any

from django.core.management import call_command, get_commands
from django.core.management.base import BaseCommand, CommandError, CommandParser

SEED_ORDER: tuple[tuple[str, int], ...] = (
    ("seed_users", 1),
    ("seed_campaigns", 2),
    ("seed_collaborations", 3),
    ("seed_contracts", 2),
    ("seed_deliverables", 2),
)


class Command(BaseCommand):
    """Run every seed command of the project in the right order."""

    help = "Run all seed commands in order: users, campaigns, ... , deliverables."

    def add_arguments(self, parser: CommandParser) -> None:
        """One count for all the commands, plus a list of names to skip."""
        parser.add_argument(
            "count",
            type=int,
            help="Base number of rows. Every command gets count * its own factor.",
        )
        parser.add_argument(
            "--skip",
            nargs="*",
            default=[],
            choices=[name for name, _ in SEED_ORDER],
            help="Seed commands to skip, for example --skip seed_contracts.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Call every seed command."""
        count: int = options["count"]
        if count <= 0:
            raise CommandError("count must be greater than 0.")

        skip: list[str] = options["skip"]
        verbosity: int = options["verbosity"]
        known: set[str] = set(get_commands())
        started: float = perf_counter()
        done: int = 0

        for name, factor in SEED_ORDER:
            if name in skip:
                self.stdout.write(self.style.WARNING(f"{name}: skipped by --skip"))
                continue
            if name not in known:
                self.stdout.write(
                    self.style.WARNING(f"{name}: no such command yet, skipped")
                )
                continue

            rows: int = count * factor
            self.stdout.write(f"{name} {rows} ...")
            call_command(name, rows, verbosity=verbosity)
            done += 1

        spent: float = perf_counter() - started
        self.stdout.write(
            self.style.SUCCESS(f"{done} seed commands in {spent:.2f} seconds")
        )
