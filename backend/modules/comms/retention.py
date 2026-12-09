"""In-app notices for the retention report (DEV-213) and, in a batch two administrators approved,
anonymising (DEV-398; GHE-16 TC54, DEV-437): the title and text are replaced by a short note and
the notice is detached from the patient. Rows stay; nothing is deleted. A patient under any lawful
hold (a hold on a request, or the clinic's own legal hold) is never counted or touched."""
from __future__ import annotations

import datetime as dt

from django.db.models import QuerySet

from foundation.cell_context import require_context
from foundation.retention import ERASED

from .models import Notification

REMOVED = "Removed after the retention period."


def _older(cutoff: dt.datetime, held: frozenset[str]) -> QuerySet[Notification]:
    ctx = require_context()
    return (Notification.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
                                        created_at__lt=cutoff)
            .exclude(person_ref__in=held).exclude(person_ref=ERASED))


def count_older(cutoff: dt.datetime, held: frozenset[str]) -> int:
    return _older(cutoff, held).count()


def erase_older(cutoff: dt.datetime, held: frozenset[str]) -> int:
    return _older(cutoff, held).update(title=REMOVED, body=REMOVED, person_ref=ERASED,
                                       booking_ref="")
