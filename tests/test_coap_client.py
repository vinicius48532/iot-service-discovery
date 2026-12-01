import asyncio
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiocoap
from aiocoap import Code, Message
from aiocoap.numbers.types import NON

from services.coap.client import parse_link_format, receive_datagram
from services.coap.server import build_discovery_link_format
from aiocoap import resource


class CoapClientSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_receive_datagram_returns_payload_and_source_address(self):
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            receiver.bind(("127.0.0.1", 0))
            receiver.setblocking(False)
            sender.sendto(b"response", receiver.getsockname())

            data, address = await receive_datagram(receiver, 1)

            self.assertEqual(data, b"response")
            self.assertEqual(address[0], "127.0.0.1")
            self.assertEqual(address[1], sender.getsockname()[1])
        finally:
            receiver.close()
            sender.close()

    async def test_receive_datagram_timeout_is_preserved(self):
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            receiver.bind(("127.0.0.1", 0))
            receiver.setblocking(False)

            with self.assertRaises(asyncio.TimeoutError):
                await receive_datagram(receiver, 0.01)
        finally:
            receiver.close()


class CoapResponseParsingTests(unittest.TestCase):
    def test_non_content_response_decodes_with_same_token(self):
        token = b"test"
        site = resource.Site()
        site.add_resource([".well-known", "core"], resource.WKCResource(site.get_resources_as_linkheader))
        payload = build_discovery_link_format(site)
        response = Message(
            code=Code.CONTENT,
            payload=payload,
            content_format=40,
            transport_tuning=aiocoap.Unreliable,
            _mid=0x5678,
            _mtype=NON,
            _token=token,
        )
        decoded = Message.decode(response.encode())
        self.assertEqual(decoded.mtype, NON)
        self.assertEqual(decoded.code, Code.CONTENT)
        self.assertEqual(decoded.token, token)
        self.assertEqual(decoded.opt.content_format, 40)
        self.assertIsNotNone(parse_link_format(decoded.payload))


if __name__ == "__main__":
    unittest.main()
