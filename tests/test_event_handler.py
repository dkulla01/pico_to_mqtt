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

    await EventHandler(broker).handle_event(_EVENT)

    (record,) = caplog.records
    assert record.levelname == "WARNING"
    assert "dropped" in record.message


@pytest.mark.asyncio
async def test_a_press_that_cant_be_published_is_dropped(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
):
    broker = mocker.create_autospec(Broker, instance=True)
    broker.publish.side_effect = ValueError("bad topic")

    await EventHandler(broker).handle_event(_EVENT)

    (record,) = caplog.records
    assert record.levelname == "ERROR"
    assert "dropped" in record.message
    assert record.exc_info, "the log has no traceback"
