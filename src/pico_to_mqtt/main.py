import asyncio
import datetime
import logging
import os
import signal
import sys
import traceback
from typing import Any, Mapping, Optional

from pico_to_mqtt.broker import Broker
from pico_to_mqtt.caseta.button_watcher import ButtonTracker
from pico_to_mqtt.caseta.topology import Topology, default_bridge
from pico_to_mqtt.config import AllConfig, get_config
from pico_to_mqtt.event_handler import EventHandler

_LOGLEVEL = os.environ.get("LOGLEVEL", "INFO").upper()
_HANDLER = logging.StreamHandler(stream=sys.stderr)
_HANDLER.setLevel(_LOGLEVEL)
_FORMATTER = logging.Formatter("%(asctime)s - %(levelname)s - %(name)s - %(message)s")
_HANDLER.setFormatter(_FORMATTER)
logging.basicConfig(level=_LOGLEVEL, handlers=[_HANDLER])
LOGGER = logging.getLogger(__name__)

_TERMINATION_SIGNALS = [
    signal.SIGHUP,
    signal.SIGTERM,
    signal.SIGINT,
]


async def shutdown(
    loop: asyncio.AbstractEventLoop, signal: Optional[signal.Signals] = None
):
    if signal:
        LOGGER.info(
            "received termination signal %s. Starting to shut down.",
            signal.name,
        )
    LOGGER.info("cancelling outstanding tasks")
    tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
    for task in tasks:
        LOGGER.debug("cancelling task %s", task)
        task.cancel()
    LOGGER.info("waiting for %d tasks to be cancelled", len(tasks))
    await asyncio.gather(*tasks, return_exceptions=True)
    loop.stop()


def handle_exception(loop: asyncio.AbstractEventLoop, context: Mapping[str, Any]):
    if "exception" in context:
        exception = context["exception"]
        LOGGER.error("caught exception %s", exception)
        if isinstance(exception, Exception):
            LOGGER.error(
                "caught exception: \n%s", "".join(traceback.format_exception(exception))
            )
    else:
        message = context["message"]
        LOGGER.info("received notification: %s", message)
    LOGGER.info("shutting down now")
    asyncio.create_task(shutdown(loop))


async def main_loop(configuration: AllConfig):
    shutdown_condition = asyncio.Condition()
    broker = Broker(configuration.mqtt_config, configuration.mqtt_credentials)

    async with asyncio.TaskGroup() as task_group:
        task_group.create_task(broker.stay_connected())
        caseta_event_handler = EventHandler(broker, shutdown_condition)
        button_tracker = ButtonTracker(
            shutdown_condition,
            caseta_event_handler,
            configuration.button_watcher_config,
            datetime.datetime.now,
        )
        current_topology: Optional[Topology] = None
        while True:
            new_topology = Topology(
                default_bridge(configuration.caseta_config),
                shutdown_condition,
                button_tracker,
            )
            await new_topology.connect()

            if not current_topology:
                LOGGER.info("connecting an initial topology instance")
                current_topology = new_topology
                current_topology.attach_callbacks()
            elif current_topology.remotes_by_id != new_topology.remotes_by_id:
                LOGGER.info(
                    "new topoology differs from existing topology. "
                    "swapping out the old topology"
                )
                old_topology = current_topology
                current_topology = new_topology
                current_topology.attach_callbacks()
                asyncio.create_task(old_topology.close())
            else:
                LOGGER.debug(
                    "the new topology is the same as the old topology. "
                    "closing the new topology instance, since we won't need it anymore"
                )
                asyncio.create_task(new_topology.close())

            wait_for_caseta_bridge_refresh_interval_task = asyncio.create_task(
                asyncio.sleep(
                    configuration.caseta_config.caseta_bridge_refresh_interval_sec
                )
            )
            wait_for_shutdown_condition_task = asyncio.create_task(
                wait_for_shutdown_condition(shutdown_condition)
            )
            finished_tasks, _unfinished_tasks = await asyncio.wait(
                [
                    wait_for_caseta_bridge_refresh_interval_task,
                    wait_for_shutdown_condition_task,
                ],
                return_when=asyncio.FIRST_COMPLETED,
            )

            if wait_for_shutdown_condition_task in finished_tasks:
                asyncio.get_running_loop().call_exception_handler(
                    {"message": "shutdown condition received"}
                )
                # The task group now waits for stay_connected, which the
                # shutdown that the handler just started will cancel.
                return
            else:
                wait_for_shutdown_condition_task.cancel()


async def wait_for_shutdown_condition(shutdown_condition: asyncio.Condition) -> None:
    async with shutdown_condition:
        await shutdown_condition.wait()


def main() -> int:
    """Returns the process's exit status: 0 after a termination signal, 1 after
    an error."""
    configuration = get_config()
    loop = asyncio.new_event_loop()
    exit_status: Optional[int] = None  # what started the shutdown decides it

    def _handle_exception(
        loop: asyncio.AbstractEventLoop, context: Mapping[str, Any]
    ) -> None:
        nonlocal exit_status
        if exit_status is None:
            exit_status = 1
        handle_exception(loop, context)

    def _report_failure(task: "asyncio.Task[None]") -> None:
        if not task.cancelled() and (exception := task.exception()):
            loop.call_exception_handler(
                {"message": "the main loop failed", "exception": exception}
            )

    for termination_signal in _TERMINATION_SIGNALS:

        def _handle_termination_signal():
            nonlocal exit_status
            if exit_status is None:
                exit_status = 0
            asyncio.create_task(shutdown(loop, termination_signal))

        loop.add_signal_handler(termination_signal, _handle_termination_signal)
    loop.set_exception_handler(_handle_exception)
    try:
        main_task = loop.create_task(main_loop(configuration))
        main_task.add_done_callback(_report_failure)
        loop.run_forever()
    finally:
        loop.close()

    LOGGER.info("shutdown work complete.")
    return exit_status or 0


if __name__ == "__main__":
    sys.exit(main())
