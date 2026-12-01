import sys
import tempfile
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
        self.assertIsNone(server.parse_search_request(request.replace(b"MX: 12", b"MX: 0")))
        self.assertIsNone(server.parse_search_request(request.replace(b"ssdp:discover", b"ssdp:alive")))
        self.assertIsNone(server.parse_search_request(request.replace(b"MX: 12\r\n", b"")))
        self.assertIsNone(server.parse_search_request(b"invalid"))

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

    def test_boot_id_increments_across_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bootid"
            self.assertEqual(server.next_boot_id(path), 1)
            self.assertEqual(server.next_boot_id(path), 2)


if __name__ == "__main__":
    unittest.main()
