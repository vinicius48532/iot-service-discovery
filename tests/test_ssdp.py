import os
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "ssdp"))

import client
import server
from ssdpy.http_helper import parse_headers


class SSDPTests(unittest.TestCase):
    def test_ssdpy_generated_msearch_contains_expected_fields(self):
        headers = parse_headers(client.build_msearch())
        self.assertEqual(headers["host"], "239.255.255.250:1900")
        self.assertEqual(headers["man"], '"ssdp:discover"')
        self.assertEqual(headers["mx"], "2")
        self.assertEqual(headers["st"], server.DEVICE_TYPE)
        self.assertEqual(headers["cpfn.upnp.org"], "iot-service-consumer")

    def test_only_valid_msearch_is_accepted_and_mx_is_capped(self):
        request = (
            b"M-SEARCH * HTTP/1.1\r\n"
            b"HOST: 239.255.255.250:1900\r\n"
            b'MAN: "ssdp:discover"\r\n'
            b"MX: 12\r\n"
            b"ST: ssdp:all\r\n\r\n"
        )
        self.assertEqual(server.parse_search_request(request), ("ssdp:all", 5))
        self.assertIsNone(
            server.parse_search_request(
                request.replace(
                    b"239.255.255.250:1900", b"192.0.2.99:1900"
                )
            )
        )
        self.assertIsNone(server.parse_search_request(request.replace(b"MX: 12", b"MX: 0")))
        self.assertIsNone(server.parse_search_request(request.replace(b"ssdp:discover", b"ssdp:alive")))
        self.assertIsNone(server.parse_search_request(request.replace(b"MX: 12\r\n", b"")))
        self.assertIsNone(server.parse_search_request(b"invalid"))

    def test_unicast_msearch_without_mx_is_accepted_with_one_second_window(self):
        request = (
            b"M-SEARCH * HTTP/1.1\r\n"
            b"HOST: 192.0.2.1:1900\r\n"
            b'MAN: "ssdp:discover"\r\n'
            b"ST: ssdp:all\r\n\r\n"
        )
        self.assertIsNone(server.parse_search_request(request))
        self.assertEqual(
            server.parse_search_request(
                request, is_unicast=True, local_ip="192.0.2.1", hostname="device"
            ),
            ("ssdp:all", 1),
        )
        hostname_request = request.replace(b"192.0.2.1", b"device")
        self.assertEqual(
            server.parse_search_request(
                hostname_request,
                is_unicast=True,
                local_ip="192.0.2.1",
                hostname="device",
            ),
            ("ssdp:all", 1),
        )
        self.assertIsNone(
            server.parse_search_request(
                request.replace(b"192.0.2.1", b"192.0.2.99"),
                is_unicast=True,
                local_ip="192.0.2.1",
                hostname="device",
            )
        )
        self.assertIsNone(
            server.parse_search_request(
                request.replace(b"192.0.2.1:1900", b"192.0.2.1:1901"),
                is_unicast=True,
                local_ip="192.0.2.1",
                hostname="device",
            )
        )

        ssdp_server = server.UPnPSSDPServer.__new__(server.UPnPSSDPServer)
        ssdp_server.device_id = uuid.uuid4()
        ssdp_server.local_ip = "192.0.2.1"
        ssdp_server.hostname = "device"
        ssdp_server._timers = []
        ssdp_server._timer_lock = threading.Lock()
        timer = Mock()
        with patch.object(server.threading, "Timer", return_value=timer) as create_timer:
            with patch.object(server.random, "random", return_value=0.9):
                ssdp_server.on_recv(
                    request, ("192.0.2.2", 1900), is_unicast=True
                )
        self.assertEqual(create_timer.call_args.args[0], 0.9)
        self.assertLessEqual(create_timer.call_args.args[0], 1)

    def test_multicast_ttl_is_configurable_and_applied_to_ssdpy_socket(self):
        with patch.dict(os.environ, {"SSDP_MULTICAST_TTL": "7"}):
            self.assertEqual(server.configured_multicast_ttl(), 7)

        def initialize_ssdpy(instance, *args, **kwargs):
            instance.sock = Mock()

        with patch.object(server.SSDPServer, "__init__", initialize_ssdpy):
            ssdp_server = server.UPnPSSDPServer(
                uuid.uuid4(),
                "http://192.0.2.1:8000/description.xml",
                "192.0.2.1",
                1,
                1,
                multicast_ttl=7,
            )
        ssdp_server.sock.setsockopt.assert_any_call(
            server.socket.IPPROTO_IP,
            server.socket.IP_MULTICAST_TTL,
            7,
        )

    def test_alive_announcement_timing_uses_short_bursts_and_random_renewal(self):
        with patch.object(server.random, "uniform", side_effect=[0.05, 0.3]):
            self.assertEqual(server.initial_alive_delay(), 0.05)
            self.assertEqual(server.alive_burst_interval(), 0.3)
        with patch.object(server.random, "randint", return_value=3):
            self.assertEqual(server.alive_burst_size(), 3)
        with patch.object(server.random, "random", return_value=0.4):
            self.assertEqual(server.alive_renewal_interval(1800), 630)
        with patch.object(server.random, "random", return_value=0):
            self.assertEqual(server.alive_renewal_interval(1800), 450)
        with patch.object(server.random, "random", return_value=0.999999):
            self.assertLess(server.alive_renewal_interval(1800), 900)
        self.assertGreaterEqual(server.initial_alive_delay(), 0)
        self.assertLessEqual(server.initial_alive_delay(), 0.1)
        self.assertIn(server.alive_burst_size(), (2, 3))
        self.assertGreaterEqual(server.alive_renewal_interval(1800), 450)
        self.assertLess(server.alive_renewal_interval(1800), 900)

    def test_alive_burst_sends_the_selected_number_of_sets(self):
        fake_event = Mock()
        fake_event.wait.return_value = False
        fake_server = Mock()
        with patch.object(server, "alive_burst_size", return_value=3):
            with patch.object(server, "alive_burst_interval", return_value=0.3):
                server.send_alive_burst(fake_server, fake_event)
        self.assertEqual(fake_server.send_alive.call_count, 3)
        self.assertEqual(fake_event.wait.call_count, 2)

    def test_ssdp_all_maps_to_the_three_usns(self):
        device_id = uuid.uuid4()
        targets = server.search_targets("ssdp:all", device_id)
        self.assertEqual(
            targets,
            (
                ("upnp:rootdevice", f"uuid:{device_id}::upnp:rootdevice"),
                (f"uuid:{device_id}", f"uuid:{device_id}"),
                (server.DEVICE_TYPE, f"uuid:{device_id}::{server.DEVICE_TYPE}"),
            ),
        )
        self.assertEqual(server.search_targets(server.DEVICE_TYPE, device_id), (targets[2],))
        self.assertEqual(server.search_targets("urn:other:device:1", device_id), ())

    def test_search_response_is_200_with_required_headers(self):
        response = server.build_search_response(
            server.DEVICE_TYPE,
            f"uuid:example::{server.DEVICE_TYPE}",
            "http://192.0.2.1:8000/description.xml",
            3,
            44,
        )
        headers = client.parse_search_response(response)
        self.assertIsNotNone(headers)
        self.assertEqual(headers["st"], server.DEVICE_TYPE)
        self.assertEqual(headers["bootid.upnp.org"], "3")
        self.assertEqual(headers["configid.upnp.org"], "44")
        self.assertEqual(headers["cache-control"], "max-age=1800")
        self.assertIsNone(client.parse_search_response(
            response.replace(server.DEVICE_TYPE.encode(), b"urn:other:device:1")
        ))

    def test_alive_uses_ssdpy_and_byebye_is_parseable(self):
        device_id = uuid.uuid4()
        ssdp_server = server.UPnPSSDPServer.__new__(server.UPnPSSDPServer)
        ssdp_server.sock = Mock()
        ssdp_server.device_id = device_id
        ssdp_server.boot_id = 4
        ssdp_server.config_id = 8
        ssdp_server.location = "http://192.0.2.1:8000/description.xml"
        ssdp_server.targets = server.search_targets("ssdp:all", device_id)

        packet = server.build_byebye(*ssdp_server.targets[2], 4, 8)
        headers = client.parse_notification(packet)
        self.assertEqual(headers["nts"], "ssdp:byebye")
        self.assertEqual(headers["nt"], server.DEVICE_TYPE)
        self.assertNotIn("location", headers)

        with patch.object(server, "create_notify_payload", wraps=server.create_notify_payload) as create_notify:
            ssdp_server.send_alive()
        self.assertEqual(create_notify.call_count, 3)
        alive = ssdp_server.sock.sendto.call_args_list[2].args[0]
        alive_headers = client.parse_notification(alive)
        self.assertEqual(alive_headers["nts"], "ssdp:alive")
        self.assertEqual(alive_headers["bootid.upnp.org"], "4")
        self.assertEqual(alive_headers["cache-control"], "max-age=1800")

    def test_description_is_namespaced_and_config_changes_with_xml(self):
        device_id = uuid.uuid4()
        config_id = server.config_id_for_description(device_id, "server-one")
        xml_data = server.build_description_xml(device_id, "server-one", config_id)
        root = ElementTree.fromstring(xml_data)
        namespace = "{urn:schemas-upnp-org:device-1-0}"
        self.assertEqual(root.attrib["configId"], str(config_id))
        self.assertEqual(root.findtext(f"{namespace}specVersion/{namespace}major"), "2")
        self.assertEqual(root.findtext(f"{namespace}specVersion/{namespace}minor"), "0")
        self.assertEqual(
            root.findtext(f"{namespace}device/{namespace}deviceType"),
            server.DEVICE_TYPE,
        )
        self.assertEqual(
            client.description_fields(xml_data)["UDN"],
            f"uuid:{device_id}",
        )
        self.assertNotEqual(
            config_id,
            server.config_id_for_description(device_id, "server-two"),
        )

    def test_cache_control_max_age_is_parsed_case_insensitively(self):
        self.assertEqual(
            client.max_age_from_headers({"cache-control": 'private, MAX-AGE="60"'}),
            60,
        )
        self.assertIsNone(client.max_age_from_headers({"cache-control": "max-age=invalid"}))

    def test_client_cache_filters_device_type_counts_uuid_and_tracks_search_bootid(self):
        device_id = str(uuid.uuid4())
        usn = f"uuid:{device_id}::{server.DEVICE_TYPE}"
        headers = {
            "st": server.DEVICE_TYPE,
            "usn": usn,
            "location": "http://192.0.2.1:8000/description.xml",
            "bootid.upnp.org": "4",
        }
        cache = {}
        self.assertEqual(
            client.parse_search_response(
                f"HTTP/1.1 200 OK\r\nST: {server.DEVICE_TYPE}\r\nUSN: {usn}\r\n"
                "LOCATION: http://192.0.2.1:8000/description.xml\r\n\r\n".encode()
            )["st"],
            server.DEVICE_TYPE,
        )
        first = client.update_device_cache(cache, headers, ("192.0.2.1", 1900), 60, now=10)
        self.assertEqual(first, (device_id, True, None))

        updated_headers = {**headers, "bootid.upnp.org": "5"}
        second = client.update_device_cache(
            cache, updated_headers, ("192.0.2.1", 1900), 60, now=20
        )
        self.assertEqual(second, (device_id, False, "4"))
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache[device_id]["boot_id"], "5")
        self.assertIsNone(
            client.parse_search_response(
                f"HTTP/1.1 200 OK\r\nST: {server.DEVICE_TYPE}\r\n"
                "USN: uuid:other::urn:other:device:1\r\n"
                "LOCATION: http://192.0.2.1/description.xml\r\n\r\n".encode()
            )
        )

    def test_client_ignores_non_device_notifications_and_byebye_removes_uuid(self):
        device_id = str(uuid.uuid4())
        usn = f"uuid:{device_id}::{server.DEVICE_TYPE}"
        other_notification = (
            b"NOTIFY * HTTP/1.1\r\n"
            b"NT: urn:other:device:1\r\n"
            b"NTS: ssdp:alive\r\n"
            + f"USN: {usn}\r\n\r\n".encode()
        )
        self.assertIsNone(client.parse_notification(other_notification))

        cache = {device_id: {"usn": usn}}
        removed = client.remove_device_from_cache(cache, usn)
        self.assertEqual(removed["usn"], usn)
        self.assertEqual(cache, {})

    def test_boot_id_increments_across_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bootid"
            self.assertEqual(server.next_boot_id(path), 1)
            self.assertEqual(server.next_boot_id(path), 2)


if __name__ == "__main__":
    unittest.main()
