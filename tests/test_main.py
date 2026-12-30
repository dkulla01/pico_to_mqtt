import asyncio
import os
import signal

import pytest
from pico_to_mqtt.main import main
from pytest_mock import MockerFixture


@pytest.fixture(autouse=True)
def _no_config(mocker: MockerFixture) -> None:
    mocker.patch("pico_to_mqtt.main.get_config")


def test_an_error_exits_non_zero(mocker: MockerFixture):
    async def main_loop(_configuration: object) -> None:
        raise ValueError("something a retry can't fix")

    mocker.patch("pico_to_mqtt.main.main_loop", main_loop)

    assert main() == 1


def test_a_shutdown_after_an_error_elsewhere_exits_non_zero(mocker: MockerFixture):
    async def main_loop(_configuration: object) -> None:
        asyncio.get_running_loop().call_exception_handler(
            {"message": "shutdown condition received"}
        )

    mocker.patch("pico_to_mqtt.main.main_loop", main_loop)

    assert main() == 1


def test_a_termination_signal_exits_zero(mocker: MockerFixture):
    async def main_loop(_configuration: object) -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(60)

    mocker.patch("pico_to_mqtt.main.main_loop", main_loop)

    assert main() == 0
