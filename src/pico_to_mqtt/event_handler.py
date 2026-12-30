import asyncio
import json
import logging
from enum import Enum

import aiomqtt
import attrs

from pico_to_mqtt.broker import Broker
from pico_to_mqtt.caseta.model import ButtonId, PicoRemote

LOGGER = logging.getLogger(__name__)


class ButtonEvent(Enum):
    SINGLE_PRESS_COMPLETED = 0
    LONG_PRESS_ONGOING = 1
    LONG_PRESS_COMPLETED = 3
    DOUBLE_PRESS_COMPLETED = 4


@attrs.frozen
class CasetaEvent:
    remote: PicoRemote
    button_id: ButtonId
    button_event: ButtonEvent


class EventHandler:
    def __init__(
        self,
        broker: Broker,
        shutdown_condition: asyncio.Condition,
    ) -> None:
        self._broker = broker
        self._shutdown_condition = shutdown_condition

    async def handle_event(self, event: CasetaEvent):
        topic = (
            f"picotomqtt/{event.remote.area_name}"
            f"/{event.remote.name}"
            f"/{event.button_id.as_mqtt_topic_friendly_name}"
        )
        payload = {
            "button_id": event.button_id.name,
            "area": event.remote.area_name,
            "action": event.button_event.name,
            "remote_type": event.remote.type,
        }
        payload_str = json.dumps(payload)
        try:
            await self._broker.publish(topic, payload_str)
        except aiomqtt.MqttError as e:
            # The broker's connection is being made again meanwhile.
            LOGGER.warning(
                "the mqtt broker can't take a message, so it's dropped. "
                "topic: %s, message: %s, exception: %s",
                topic,
                payload_str,
                e,
            )
        except Exception as e:
            LOGGER.error(
                (
                    "encountered an error trying to publish mqtt message. "
                    "topic: %s, message: %s, exception: %s"
                ),
                topic,
                payload_str,
                e,
            )
            async with self._shutdown_condition:
                self._shutdown_condition.notify()
            raise e
