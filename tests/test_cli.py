import asyncio
import io
import logging
import re
import socket
from types import SimpleNamespace

import pytest

from zigpy_cli import cli as cli_module
from zigpy_cli.cli import (
    _configure_cli_logging,
    click_coroutine,
    get_or_create_event_loop,
)
from zigpy_cli.const import TRACE


@pytest.fixture(autouse=True)
def reset_loop():
    """Keep the module-level loop from leaking between tests."""
    cli_module._LOOP = None
    asyncio.set_event_loop(None)

    yield

    if cli_module._LOOP is not None and not cli_module._LOOP.is_closed():
        cli_module._LOOP.close()

    cli_module._LOOP = None
    asyncio.set_event_loop(None)


def test_click_coroutine_without_running_loop():
    """`click_coroutine` works when no event loop exists yet.

    Python 3.14's `asyncio.get_event_loop()` raises instead of creating one.
    """
    asyncio.set_event_loop(None)

    @click_coroutine
    async def cmd(value):
        await asyncio.sleep(0)
        return value * 2

    assert cmd(21) == 42


def test_click_coroutine_reuses_the_same_loop():
    """All callbacks must share a loop: the group creates the app, the
    subcommand uses it, and the cleanup callback shuts it down."""
    loops = []

    @click_coroutine
    async def cmd():
        loops.append(asyncio.get_running_loop())

    cmd()
    cmd()

    assert loops[0] is loops[1]
    assert loops[0] is get_or_create_event_loop()


def test_get_or_create_event_loop_replaces_closed_loop():
    loop = get_or_create_event_loop()
    loop.close()

    new_loop = get_or_create_event_loop()

    assert new_loop is not loop
    assert not new_loop.is_closed()


def test_get_or_create_event_loop_reregisters_cleared_loop():
    """The loop stays registered as current even if something else clears it.

    Radio libraries call `asyncio.get_event_loop()` at runtime, which fails on
    Python 3.14 when no loop is set.
    """
    loop = get_or_create_event_loop()
    asyncio.set_event_loop(None)

    assert get_or_create_event_loop() is loop
    assert asyncio.get_event_loop() is loop


@pytest.mark.parametrize(
    "verbosity,level",
    [
        (0, logging.WARNING),
        (1, logging.INFO),
        (2, logging.DEBUG),
        (3, TRACE),
        (4, TRACE),
    ],
)
def test_cli_logging_level(mocker, verbosity, level):
    logger = logging.Logger("zigpy_cli_test")
    root_logger = logging.Logger("root")
    mocker.patch("zigpy_cli.cli.LOGGER", logger)
    mocker.patch("zigpy_cli.cli.ROOT_LOGGER", root_logger)
    configure_logging = mocker.patch("zigpy_cli.cli._configure_cli_logging")

    cli_module.cli.callback(verbosity)

    assert logger.level == level
    assert root_logger.level == level
    configure_logging.assert_called_once_with(level)


def test_cli_logging_format_and_handler_reuse(mocker, capsys, monkeypatch):
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    logger = logging.Logger("zigpy_cli_test", level=logging.INFO)
    mocker.patch("zigpy_cli.cli.ROOT_LOGGER", logger)

    _configure_cli_logging(logging.WARNING)
    handler = logger.handlers[0]
    assert handler.level == logging.WARNING
    _configure_cli_logging(logging.INFO)
    logger.info("test message")

    assert logger.handlers == [handler]
    output = capsys.readouterr().err
    assert re.fullmatch(
        rf"\d{{4}}-\d{{2}}-\d{{2}} \d{{2}}:\d{{2}}:\d{{2}}\.\d{{3}} "
        rf"{re.escape(socket.gethostname())} zigpy_cli_test INFO test message\n",
        output,
    )


def test_cli_logging_colors_trace_level(mocker, monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    stream = io.StringIO()
    stream.isatty = lambda: True
    logger = logging.Logger("zigpy_cli_test", level=TRACE)
    logger.addHandler(logging.StreamHandler(stream))
    mocker.patch("zigpy_cli.cli.ROOT_LOGGER", logger)
    mocker.patch("zigpy_cli.cli.sys", SimpleNamespace(stderr=stream))

    _configure_cli_logging(TRACE)
    record = logging.LogRecord("zigpy_cli_test", TRACE, __file__, 1, "trace", (), None)
    record.levelname = "TRACE"
    logger.handle(record)

    assert "TRACE" in stream.getvalue()
    assert "\x1b[" in stream.getvalue()
