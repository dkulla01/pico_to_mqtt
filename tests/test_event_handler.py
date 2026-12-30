import asyncio

import aiomqtt
import pytest
from pico_to_mqtt.broker import Broker
from pico_to_mqtt.caseta.model import ButtonId, PicoRemote, PicoRemoteType
from pico_to_mqtt.event_handler import ButtonEvent, CasetaEvent, EventHandler
from pytest_mock import MockerFixture

_REMOTE = PicoRemote(
    1,
    PicoRemoteType.PICO_THREE_BUTTON_RAISE_LOWER,
    "remote",
    "office",
    {2: ButtonId.POWER_ON},
)
_EVENT = CasetaEvent(_REMOTE, ButtonId.POWER_ON, ButtonEvent.SINGLE_PRESS_COMPLETED)


@pytest.mark.asyncio
async def test_a_press_the_broker_cant_take_is_dropped(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
):
    broker = mocker.create_autospec(Broker, instance=True)
    broker.publish.side_effect = aiomqtt.MqttError("not connected")
    shutdown_condition = mocker.create_autospec(asyncio.Condition, instance=True)

    await EventHandler(broker, shutdown_condition).handle_event(_EVENT)

    shutdown_condition.notify.assert_not_called()
    assert "dropped" in caplog.text


@pytest.mark.asyncio
async def test_any_other_publish_error_shuts_down(mocker: MockerFixture):
    broker = mocker.create_autospec(Broker, instance=True)
    broker.publish.side_effect = ValueError("bad topic")
    shutdown_condition = asyncio.Condition()
    notify = mocker.spy(shutdown_condition, "notify")

    with pytest.raises(ValueError):
        await EventHandler(broker, shutdown_condition).handle_event(_EVENT)

    notify.assert_called_once()
