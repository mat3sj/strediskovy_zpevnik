"""Dump songs to JSON so an LLM can normalize the chord/lyric text offline."""

from django.core.management.base import BaseCommand

from songs.models import Song
from songs.serialization import export_songs_json


class Command(BaseCommand):
    help = "Export songs to JSON (stdout by default). Re-import with import_songs."

    def add_arguments(self, parser):
        parser.add_argument("-o", "--output", help="Write to this file instead of stdout.")
        parser.add_argument(
            "--ids",
            nargs="+",
            type=int,
            help="Export only these song ids (default: all songs).",
        )

    def handle(self, *args, **options):
        songs = Song.objects.all()
        if options["ids"]:
            songs = songs.filter(pk__in=options["ids"])
        payload = export_songs_json(songs.in_alphabetical_order())

        if options["output"]:
            with open(options["output"], "w", encoding="utf-8") as handle:
                handle.write(payload + "\n")
            self.stdout.write(
                self.style.SUCCESS(f"Exported {songs.count()} songs to {options['output']}")
            )
        else:
            self.stdout.write(payload)
