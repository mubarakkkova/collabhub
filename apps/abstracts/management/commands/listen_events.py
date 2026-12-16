"""Listen to the Redis channel of the project: python manage.py listen_events.

The command does not end by itself: it waits for messages until Ctrl+C.
"""

import json
from typing import Any

from django.core.management.base import BaseCommand
from django_redis import get_redis_connection

from apps.abstracts.events import EVENTS_CHANNEL


class Command(BaseCommand):
    """Print every event that the project publishes to Redis."""

    help = "Subscribe to the Redis channel of the project and print the events."

    def handle(self, *args: Any, **options: Any) -> None:
        """Subscribe and print messages until Ctrl+C."""
        client: Any = get_redis_connection("default")
        pubsub: Any = client.pubsub()
        pubsub.subscribe(EVENTS_CHANNEL)
        self.stdout.write(f"Listening to '{EVENTS_CHANNEL}'. Stop with Ctrl+C.")

        try:
            for message in pubsub.listen():
                if message["type"] != "message":
                    continue
                event: dict[str, Any] = json.loads(message["data"])
                self.stdout.write(self.style.SUCCESS(f"New event: {event}"))
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")
        finally:
            pubsub.close()
