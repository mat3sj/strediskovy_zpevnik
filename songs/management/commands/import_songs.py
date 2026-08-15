"""Write a (possibly LLM-edited) JSON export back onto the library, matching by id."""

import sys

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from songs.serialization import import_songs


class Command(BaseCommand):
    help = "Import songs from a JSON file produced by export_songs; updates by id."

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", help="JSON file to read (default: stdin).")
        parser.add_argument(
            "--create",
            action="store_true",
            help="Create songs whose id is unknown or missing (default: skip them).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would change without writing anything.",
        )

    def handle(self, *args, **options):
        if options["path"]:
            with open(options["path"], "rb") as handle:
                raw = handle.read()
        else:
            raw = sys.stdin.read()

        try:
            report = import_songs(
                raw, allow_create=options["create"], dry_run=options["dry_run"]
            )
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc

        for song_id, title in report.updated:
            self.stdout.write(f"updated  #{song_id} {title}")
        for song_id, title in report.created:
            self.stdout.write(f"created  #{song_id} {title}")
        for identifier, reason in report.skipped:
            self.stdout.write(self.style.WARNING(f"skipped  {identifier}: {reason}"))

        prefix = "Dry run: " if options["dry_run"] else ""
        self.stdout.write(self.style.SUCCESS(prefix + report.summary()))
