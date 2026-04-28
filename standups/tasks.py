from django.tasks import task

from core.task_utils import track_status


@task()
def process_standup_task(standup_id: int) -> str:
    from .models import Standup
    from .services import process_standup

    standup = Standup.objects.get(pk=standup_id)
    with track_status(standup):
        process_standup(
            standup.raw_transcript, standup.date.isoformat(), standup=standup
        )
    return standup.slug
