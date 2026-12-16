"""Redis Pub/Sub: one place that publishes the events of the project.

Pub/Sub is not a queue. Redis does not keep a message: everybody who listens
to the channel right now gets it, and if nobody listens the message is lost.
So it is used for live events (a dashboard, a bot), never for work that must
be done. Work that must be done goes to Celery.
"""

import json
from typing import Any

from django_redis import get_redis_connection

EVENTS_CHANNEL = "collabhub:events"


def publish_event(name: str, **payload: Any) -> int:
    """Send one event to the channel. Return how many subscribers got it."""
    client: Any = get_redis_connection("default")
    message: str = json.dumps({"event": name, **payload}, default=str)
    return int(client.publish(EVENTS_CHANNEL, message))
