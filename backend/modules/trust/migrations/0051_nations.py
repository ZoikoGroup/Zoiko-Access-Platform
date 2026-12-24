"""A site's UK nation, and registrations limited to a nation from the same fixed list (DEV-884).

A registration already limited to an area in free text (DEV-877) keeps its limit only when the
words name a nation ("England", "scotland", "GB-WLS", ...). Anything else is cleared, so it then
counts everywhere it did not before: the migration says how many, and nothing else about them."""
from django.db import migrations, models

NATIONS = {"GB-ENG": "England", "GB-SCT": "Scotland", "GB-WLS": "Wales",
           "GB-NIR": "Northern Ireland"}


def to_codes(apps, schema_editor):
    Qualification = apps.get_model("trust", "Qualification")
    by_word = {**{c.lower(): c for c in NATIONS}, **{n.lower(): c for c, n in NATIONS.items()}}
    cleared = 0
    for q in Qualification.objects.exclude(area=""):
        code = by_word.get(" ".join(q.area.split()).lower(), "")
        cleared += not code
        Qualification.objects.filter(pk=q.pk).update(area=code)
    if cleared:
        print(f"  trust 0051: {cleared} registration area(s) did not name a UK nation; cleared")


class Migration(migrations.Migration):

    dependencies = [("trust", "0050_registration_area")]

    operations = [
        migrations.AddField(
            model_name="organization",
            name="nation",
            field=models.CharField(
                blank=True, default="", max_length=6,
                choices=[("GB-ENG", "England"), ("GB-SCT", "Scotland"), ("GB-WLS", "Wales"),
                         ("GB-NIR", "Northern Ireland")]),
        ),
        migrations.AlterField(
            model_name="qualification",
            name="area",
            field=models.CharField(
                blank=True, default="", max_length=60,
                choices=[("GB-ENG", "England"), ("GB-SCT", "Scotland"), ("GB-WLS", "Wales"),
                         ("GB-NIR", "Northern Ireland")]),
        ),
        migrations.RunPython(to_codes, migrations.RunPython.noop),
    ]
