import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import AsyncIterator, Optional

import aiomqtt
import pytest
from pico_to_mqtt.broker import Broker, new_mqtt_client
from pico_to_mqtt.config import MqttConfig, MqttCredentials
from pytest_mock import MockerFixture

_MQTT_CONFIG = MqttConfig(
    path_to_mqtt_client_cert=Path("/certs/mqtt.crt"),
    path_to_mqtt_client_key=Path("/certs/mqtt.key"),
    path_to_mqtt_client_ca=Path("/certs/mqtt-ca.pem"),
    hostname="broker.local",
    port=8883,
)


class FakeClient:
    """One connection to a broker, as aiomqtt.Client makes it: `lost` drops it."""

    def __init__(self, connect_error: Optional[Exception] = None) -> None:
        self.connect_error = connect_error
        self.connected = asyncio.Event()
        self.lost = asyncio.Event()
        self.published: list[tuple[str, str]] = []

    async def __aenter__(self) -> "FakeClient":
        if self.connect_error:
            raise self.connect_error
        self.connected.set()
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        # aiomqtt raises what broke the connection, whatever ended the block.
        if self.lost.is_set():
            raise ConnectionResetError("connection reset")

    @asynccontextmanager
    async def messages(self) -> AsyncIterator[AsyncIterator[None]]:
        yield self._messages()

    async def _messages(self) -> AsyncIterator[None]:
        await self.lost.wait()
        raise aiomqtt.MqttError("Disconnected during message iteration")
        yield

    async def publish(self, topic: str, payload: str) -> None:
        self.published.append((topic, payload))


def broker_with_clients(mocker: MockerFixture, *clients: FakeClient) -> Broker:
    mocker.patch("pico_to_mqtt.broker.new_mqtt_client", side_effect=clients)
    return Broker(_MQTT_CONFIG, MqttCredentials(), timedelta(milliseconds=1))


async def assert_cancel_ends(task: "asyncio.Task[None]") -> None:
    task.cancel()
    done, _pending = await asyncio.wait([task], timeout=1)
    assert done, "cancelling didn't end the task"
    assert task.cancelled()


@pytest.mark.asyncio
async def test_reconnects_after_losing_the_connection(mocker: MockerFixture):
    first, second = FakeClient(), FakeClient()
    broker = broker_with_clients(mocker, first, second)
    task = asyncio.create_task(broker.stay_connected())
    await asyncio.wait_for(first.connected.wait(), timeout=1)
    await broker.publish("topic", "before")

    first.lost.set()
    await asyncio.wait_for(second.connected.wait(), timeout=1)
    await broker.publish("topic", "after")

    assert first.published == [("topic", "before")]
    assert second.published == [("topic", "after")]
    await assert_cancel_ends(task)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        pytest.param(aiomqtt.MqttError("Connection refused"), id="mqtt-error"),
        pytest.param(ConnectionResetError("reset"), id="os-error"),
    ],
)
async def test_retries_a_connection_that_fails(mocker: MockerFixture, error: Exception):
    refused, accepted = FakeClient(connect_error=error), FakeClient()
    broker = broker_with_clients(mocker, refused, accepted)
    task = asyncio.create_task(broker.stay_connected())

    await asyncio.wait_for(accepted.connected.wait(), timeout=1)

    await assert_cancel_ends(task)


@pytest.mark.asyncio
async def test_publish_fails_while_disconnected(mocker: MockerFixture):
    broker = broker_with_clients(mocker)

    with pytest.raises(aiomqtt.MqttError, match="not connected"):
        await broker.publish("topic", "payload")


@pytest.mark.asyncio
async def test_a_missing_cert_is_not_retried():
    broker = Broker(_MQTT_CONFIG, MqttCredentials(), timedelta(milliseconds=1))

    with pytest.raises(FileNotFoundError):
        await asyncio.wait_for(broker.stay_connected(), timeout=1)


@pytest.mark.asyncio
async def test_cancelling_as_the_connection_is_lost_ends_it(mocker: MockerFixture):
    client = FakeClient()
    broker = broker_with_clients(mocker, client, FakeClient())
    task = asyncio.create_task(broker.stay_connected())
    await asyncio.wait_for(client.connected.wait(), timeout=1)

    # No await between these two, so the task sees both at once: the connection
    # is lost and it's told to stop.
    client.lost.set()
    await assert_cancel_ends(task)


def test_new_mqtt_client_without_credentials_passes_no_username_or_password(
    mocker: MockerFixture,
):
    mock_client = mocker.patch("pico_to_mqtt.broker.aiomqtt.Client")

    new_mqtt_client(_MQTT_CONFIG, MqttCredentials())

    _args, kwargs = mock_client.call_args
    assert kwargs["username"] is None
    assert kwargs["password"] is None
    assert kwargs["tls_params"].certfile == "/certs/mqtt.crt"


def test_new_mqtt_client_with_credentials_passes_username_and_password(
    mocker: MockerFixture,
):
    mock_client = mocker.patch("pico_to_mqtt.broker.aiomqtt.Client")

    new_mqtt_client(_MQTT_CONFIG, MqttCredentials(username="pico", password="pw"))

    _args, kwargs = mock_client.call_args
    assert kwargs["username"] == "pico"
    assert kwargs["password"] == "pw"
