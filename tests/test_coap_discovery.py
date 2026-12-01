import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiocoap
from aiocoap import Code, Message
from aiocoap.numbers.types import NON

from services.coap.server import build_discovery_link_format, decode_discovery_request
from aiocoap import resource


class TimeResource(resource.Resource):
    def get_link_description(self, request=None):
        return {"rt": "time.core"}


class SensorResource(resource.ObservableResource):
    def get_link_description(self, request=None):
        return {"rt": "temperature.sensor", "obs": None}


class CoapDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.site = resource.Site()
        self.site.add_resource([".well-known", "core"], resource.WKCResource(self.site.get_resources_as_linkheader))
        self.site.add_resource(["time"], TimeResource())
        self.site.add_resource(["sensor"], SensorResource())

    def test_non_get_wellknown_is_decoded(self):
        message = Message(
            code=Code.GET,
            uri="coap://224.0.1.187:5683/.well-known/core",
            transport_tuning=aiocoap.Unreliable,
            _mid=0x1234,
            _mtype=NON,
            _token=b"test",
        )
        result = decode_discovery_request(message.encode())
        self.assertIsNotNone(result)
        decoded, rt_filter = result
        self.assertEqual(decoded.token, b"test")
        self.assertIsNone(rt_filter)

    def test_con_get_is_ignored(self):
        message = Message(
            code=Code.GET,
            uri="coap://224.0.1.187:5683/.well-known/core",
            transport_tuning=aiocoap.Reliable,
            _mid=0x1234,
            _mtype=0,
            _token=b"test",
        )
        self.assertIsNone(decode_discovery_request(message.encode()))

    def test_malformed_datagram_is_ignored(self):
        self.assertIsNone(decode_discovery_request(b"\xff\xff"))

    def test_rt_filter_returns_only_matching_resource(self):
        message = Message(
            code=Code.GET,
            uri="coap://224.0.1.187:5683/.well-known/core?rt=time.core",
            transport_tuning=aiocoap.Unreliable,
            _mid=0x1234,
            _mtype=NON,
            _token=b"test",
        )
        decoded = decode_discovery_request(message.encode())
        self.assertIsNotNone(decoded)
        payload = build_discovery_link_format(self.site, decoded[1])
        self.assertIn(b"/time", payload)
        self.assertNotIn(b"/sensor", payload)

    def test_sensor_link_format_includes_obs(self):
        payload = build_discovery_link_format(self.site)
        self.assertIn(b"/sensor", payload)
        self.assertIn(b"obs", payload)


if __name__ == "__main__":
    unittest.main()
