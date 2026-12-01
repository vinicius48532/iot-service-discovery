import asyncio
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.coap.client import receive_datagram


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


if __name__ == "__main__":
    unittest.main()
