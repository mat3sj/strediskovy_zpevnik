"""Fill the derived sort/search columns for songs that predate them.

``Song.save()`` keeps these in sync from now on, but existing rows were written
before the columns existed and would otherwise sort and search as empty strings.
"""

from django.db import migrations


def backfill(apps, schema_editor):
    from songs.models import fold

    Song = apps.get_model("songs", "Song")
    updates = []
    for song in Song.objects.all().iterator():
        song.sort_key = fold(song.title)[:200]
        song.search_text = fold(f"{song.title}\n{song.author}\n{song.body}")
        updates.append(song)
    Song.objects.bulk_update(updates, ["sort_key", "search_text"], batch_size=200)


class Migration(migrations.Migration):
    dependencies = [
        ("songs", "0003_alter_song_options_song_search_text_song_sort_key_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop, elidable=True),
    ]
