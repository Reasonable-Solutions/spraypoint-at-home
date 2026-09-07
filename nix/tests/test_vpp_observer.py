from pathlib import Path
import json
import shutil
import struct
import tempfile
import unittest

from probe import MAGIC, PAYLOAD
from vpp_fabric import Fabric, ethernet_pcap, qemu_nic
from vpp_perf import cpu_load, pairs, traffic_metrics


class VppCaptureTests(unittest.TestCase):
    def test_large_json_uses_file_transfer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "large.json"
            expected = {"flows": list(range(100000))}
            source.write_text(json.dumps(expected))

            class Machine:
                name = "r0"
                out_dir = root / "output"

                def copy_from_machine(self, path, destination):
                    target = self.out_dir / destination / Path(path).name
                    target.parent.mkdir(parents=True)
                    shutil.copy(path, target)

            self.assertEqual(Fabric.read_json(None, Machine(), str(source)), expected)

    def test_performance_matrices_and_cpu_accounting(self):
        self.assertEqual(pairs([0, 1, 2], "permutation"), [(0, 1), (1, 2), (2, 0)])
        self.assertEqual(len(pairs([0, 1, 2], "all-pairs")), 6)
        result = cpu_load("cpu0 0 0 0 0 0 0 0 0\n", "cpu0 20 0 10 60 0 0 10 0\n")
        self.assertEqual(result["cpu0"], {"busy_percent": 40, "softirq_percent": 10})

    def test_incomplete_traffic_matrix_is_not_a_throughput_result(self):
        raw = [
            {
                "router": 0,
                "exit_code": 0,
                "errors": [],
                "flows": [
                    {
                        "dst": 1,
                        "iperf": {
                            "end": {
                                "sum_received": {
                                    "bits_per_second": 100,
                                    "bytes": 125,
                                    "lost_packets": 2,
                                    "packets": 12,
                                },
                                "sum_sent": {
                                    "bits_per_second": 120,
                                    "bytes": 150,
                                    "retransmits": 3,
                                },
                            }
                        },
                    }
                ],
            }
        ]
        result = traffic_metrics(raw, "udp")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["received_bps"], 100)
        self.assertEqual(result["sent_bps"], 120)
        self.assertEqual(result["jain_fairness"], 1)
        tcp = traffic_metrics(raw, "tcp")
        self.assertIsNone(tcp["lost_packets"])
        self.assertEqual(tcp["tcp_retransmits"], 3)
        raw[0]["flows"].append(
            {
                "dst": 2,
                "iperf": {
                    "error": "unable to read from stream socket: Resource temporarily unavailable",
                    "intervals": [],
                },
            }
        )
        raw[0]["exit_code"] = 1
        raw[0]["errors"] = [{"dst": 2, "code": 1}]
        result = traffic_metrics(raw, "udp")
        self.assertEqual(result["status"], "setup_failed")
        self.assertIsNone(result["received_bps"])
        self.assertIsNone(result["sent_bps"])
        self.assertIsNone(result["lost_packets"])
        self.assertIsNone(result["jain_fairness"])
        with self.assertRaises(AssertionError):
            traffic_metrics(raw, "tcp")
        raw[0]["flows"][1]["iperf"]["intervals"] = [{}]
        with self.assertRaises(AssertionError):
            traffic_metrics(raw, "udp")

    def test_qemu_link_target_is_resolved_by_mac(self):
        network = "virtio-net-pci.0: index=0,type=nic,macaddr=52:54:00:12:01:01\n  virtio-net-pci.4: index=4,type=nic,macaddr=52:54:00:12:07:01\n"
        self.assertEqual(qemu_nic(network, "52:54:00:12:07:01"), "virtio-net-pci.4")
        with self.assertRaises(AssertionError):
            qemu_nic(network, "52:54:00:12:08:01")

    def capture(self, port=45000):
        mac = bytes.fromhex("020000000001")
        payload = PAYLOAD.pack(MAGIC, 7, 42, 0, 0)
        ip = bytearray(20)
        ip[0], ip[8], ip[9] = 0x45, 63, 17
        packet = b"\x02\x00\x00\x00\x00\x02" + mac + b"\x08\x00" + ip
        packet += struct.pack("!HHHH", 10001, port, 8 + len(payload), 0) + payload
        header = struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 128, 1)
        return mac, header + struct.pack(
            "<IIII", 0, 0, len(packet), len(packet)
        ) + packet

    def parse(self, content, macs):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.pcap"
            path.write_bytes(content)
            found = {}
            ethernet_pcap(path, 0, macs, 7, found)
            return found

    def test_egress_identity_and_ttl(self):
        mac, content = self.capture()
        self.assertEqual(self.parse(content, {mac: 2}), {(42, 0): [(63, 0, 2)]})

    def test_ack_is_not_a_second_forwarding_observation(self):
        mac, content = self.capture(port=10001)
        self.assertEqual(self.parse(content, {mac: 2}), {})

    def test_truncation_and_unknown_egress_fail(self):
        mac, content = self.capture()
        with self.assertRaises(AssertionError):
            self.parse(content[:-1], {mac: 2})
        with self.assertRaises(KeyError):
            self.parse(content, {})
