import json
from unittest import mock

import pytest
from click.testing import CliRunner
from zigpy.application import ControllerApplication

import zigpy_cli.__main__  # noqa: F401
from zigpy_cli.cli import cli


@pytest.fixture
def app():
    """Replace the radio library's application."""
    app = mock.AsyncMock(spec=ControllerApplication)
    app.state = mock.MagicMock()
    app.state.network_info.channel = 15

    with mock.patch(
        "zigpy_znp.zigbee.application.ControllerApplication", return_value=app
    ):
        yield app


@pytest.mark.parametrize("num_scans", [1, 3])
def test_energy_scan_count(app, num_scans):
    app.energy_scan.return_value = {channel: 10.0 for channel in range(11, 27)}

    result = CliRunner().invoke(
        cli, ["radio", "znp", "/dev/null", "energy-scan", "-n", str(num_scans)]
    )

    assert result.exit_code == 0, result.output
    assert app.energy_scan.await_count == num_scans


def test_network_scan_count(app):
    async def network_scan(channels, duration_exp):
        scanned.extend(channels)
        return
        yield

    scanned = []
    app.network_scan = network_scan

    result = CliRunner().invoke(
        cli, ["radio", "znp", "/dev/null", "network-scan", "-n", "2", "-c", "15,20"]
    )

    assert result.exit_code == 0, result.output
    assert scanned == [15, 20]


def test_interleave_combine(tmp_path):
    output = tmp_path / "output.pcap"
    packet = {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "rssi": -50,
        "lqi": 200,
        "channel": 15,
        "data": "aabbccdd",
    }

    result = CliRunner().invoke(
        cli,
        ["pcap", "interleave-combine", "--output", str(output)],
        input=(json.dumps(packet) + "\n") * 2,
    )

    assert result.exit_code == 0, result.output
    assert output.read_bytes().count(bytes.fromhex("aabbccdd")) == 2


def _ota_packet(**payload):
    return {
        "_source": {
            "layers": {
                "zbee_aps": {"zbee_aps.cluster": "0x0019"},
                "zbee_zcl": {
                    "Payload": {
                        "zbee_zcl_general.ota.status": "0x00",
                        "zbee_zcl_general.ota.file.version": "1",
                        "zbee_zcl_general.ota.image.type": "2",
                        "zbee_zcl_general.ota.manufacturer_code": "3",
                        **{f"zbee_zcl_general.ota.{k}": v for k, v in payload.items()},
                    }
                },
            }
        }
    }


@pytest.mark.parametrize(
    "size, chunks, expected, num_inconsistent",
    [
        (4, {0: "0102", 2: "0304"}, "01020304", 0),
        # A single missing byte, at the end and in between
        (5, {0: "0102", 2: "0304"}, "01020304ab", 0),
        (6, {0: "0102", 3: "0405"}, "0102ab0405ab", 0),
        (8, {2: "0304"}, "abab0304abababab", 0),
        # Chunks overlap, with the same and with different contents
        (4, {0: "01020304", 2: "0304"}, "01020304", 0),
        (4, {0: "01020304", 2: "0505"}, "01020505", 1),
        # Only a part of the chunk was captured before
        (4, {0: "0102", 1: "0203"}, "010203ab", 0),
        (4, {0: "0102", 1: "0503"}, "010503ab", 1),
        # Chunks past the end of the image
        (4, {0: "01020304", 4: "0506"}, "010203040506", 1),
        (4, {0: "010203", 3: "0405"}, "0102030405", 1),
        (4, {0: "01020304", 3: "040506", 4: "0506"}, "010203040506", 2),
    ],
)
def test_reconstruct_from_pcaps(
    tmp_path, caplog, size, chunks, expected, num_inconsistent
):
    packets = [_ota_packet(**{"image.size": str(size)})] + [
        _ota_packet(
            **{
                "file.offset": str(offset),
                "image.data": bytes.fromhex(data).hex(":"),
            }
        )
        for offset, data in chunks.items()
    ]

    with mock.patch("zigpy_cli.ota.subprocess.run") as run:
        run.return_value.stdout = json.dumps(packets)
        result = CliRunner().invoke(
            cli,
            ["ota", "reconstruct-from-pcaps", "--output-root", str(tmp_path), "x.pcap"],
        )

    assert result.exit_code == 0, result.output
    (image,) = tmp_path.glob("*.ota")
    assert image.read_bytes().hex() == expected
    assert caplog.text.count("Inconsistent") == num_inconsistent
