import contextlib
import io
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mdns"))

import browser
import publisher
from zeroconf import ServiceInfo


class MdnsTests(unittest.TestCase):
    def test_service_type_is_accepted_by_zeroconf(self):
        info = ServiceInfo(
            publisher.SERVICE_TYPE,
            f"server.{publisher.SERVICE_TYPE}",
            addresses=[socket.inet_aton("192.0.2.1")],
            port=publisher.PORT,
            server="server.local.",
        )
        self.assertEqual(info.type, publisher.SERVICE_TYPE)

    def test_update_service_resolves_and_prints_current_details(self):
        info = Mock()
        info.parsed_addresses.return_value = ["192.0.2.10"]
        info.port = 8080
        info.properties = {b"version": b"2.0"}
        zc = Mock()
        zc.get_service_info.return_value = info
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            browser.Listener().update_service(zc, browser.SERVICE_TYPE, "server._myservice._tcp.local.")

        zc.get_service_info.assert_called_once_with(
            browser.SERVICE_TYPE,
            "server._myservice._tcp.local.",
        )
        self.assertIn("UPDATED", output.getvalue())
        self.assertIn("192.0.2.10:8080", output.getvalue())
        self.assertIn("2.0", output.getvalue())

    def test_unavailable_details_are_reported_for_update(self):
        zc = Mock()
        zc.get_service_info.return_value = None
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            browser.Listener().update_service(zc, browser.SERVICE_TYPE, "server._myservice._tcp.local.")

        self.assertIn("service details not available", output.getvalue())


if __name__ == "__main__":
    unittest.main()
