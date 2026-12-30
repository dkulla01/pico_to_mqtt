import asyncio
import logging
from datetime import timedelta
from typing import Optional

import aiomqtt

from pico_to_mqtt.config import MqttConfig, MqttCredentials

LOGGER = logging.getLogger(__name__)


def new_mqtt_client(
    mqtt_config: MqttConfig, mqtt_credentials: MqttCredentials
) -> aiomqtt.Client:
    tls_params = aiomqtt.TLSParameters(
        ca_certs=mqtt_config.path_to_mqtt_client_ca.as_posix(),
        certfile=mqtt_config.path_to_mqtt_client_cert.as_posix(),
        keyfile=mqtt_config.path_to_mqtt_client_key.as_posix(),
    )
    return aiomqtt.Client(
        mqtt_config.hostname,
        mqtt_config.port,
        username=mqtt_credentials.username,
        password=mqtt_credentials.password,
        tls_params=tls_params,
    )


class Broker:
    """The connection to the MQTT broker, made again whenever it's lost."""

    def __init__(
        self,
        mqtt_config: MqttConfig,
        mqtt_credentials: MqttCredentials,
        retry_interval: timedelta = timedelta(seconds=2),
    ) -> None:
        self._mqtt_config = mqtt_config
        self._mqtt_credentials = mqtt_credentials
        self._retry_interval = retry_interval
        self._connected_client: Optional[aiomqtt.Client] = None

    async def publish(self, topic: str, payload: str) -> None:
        """Raises aiomqtt.MqttError if the broker can't take the message now. It
        isn't queued: a light that switches long after the press is worse than
        one that doesn't switch."""
        if self._connected_client is None:
            raise aiomqtt.MqttError("not connected to the broker")
        await self._connected_client.publish(topic, payload)

    async def stay_connected(self) -> None:
        """Runs until it's cancelled, or hits an error a retry can't fix, such
        as a missing cert."""
        while True:
            # A new client each time: aiomqtt 1.2.1 never releases a client's
            # lock if connecting times out, so that client can't connect again.
            # It also reads the certs again, in case they were renewed.
            client = new_mqtt_client(self._mqtt_config, self._mqtt_credentials)
            try:
                await self._hold_connection(client)
            # aiomqtt lets some socket errors through as they are.
            except (aiomqtt.MqttError, OSError) as e:
                # If we're told to stop just as the connection drops, aiomqtt's
                # cleanup raises the connection error in place of the
                # CancelledError. Retrying then would ignore the request to
                # stop, so check for one and stop.
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    raise asyncio.CancelledError() from e
                LOGGER.warning(
                    "no connection to the mqtt broker: %s. retrying in %s s",
                    e,
                    self._retry_interval.total_seconds(),
                )
            await asyncio.sleep(self._retry_interval.total_seconds())

    async def _hold_connection(self, client: aiomqtt.Client) -> None:
        """Connects, then raises when the connection is lost."""
        async with client:
            LOGGER.info("connected to the mqtt broker")
            self._connected_client = client
            try:
                # Wait here until the connection is lost. messages() is what the
                # broker sends us, which is nothing, as we don't subscribe to
                # anything. So this loop just sleeps, until aiomqtt raises an
                # MqttError in it because the connection is gone.
                async with client.messages() as messages:
                    async for _message in messages:
                        pass
            finally:
                self._connected_client = None
