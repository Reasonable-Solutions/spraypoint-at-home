import struct
import tempfile
import unittest
from pathlib import Path

from flowlet import (
    BPF_CONFIG_FMT,
    BPF_STATS_FMT,
    FC_FLAG_ADAPTIVE_PAUSE,
    FC_FLAG_ECN_TRIGGER,
    FC_FLAG_ROCE_CNP_PACING,
    MODE_FLOWCUT,
    MODE_FLOWLET,
    OUTER_DPORT,
    SPFL_HEADER,
    SPFL_MAGIC,
    aggregate_tcp_transport,
    build_strategy_map,
    diff_roce_hw_counters,
    extract_bpf_prog_id,
    format_summary,
    host_routers,
    is_adaptive_strategy,
    link_counter_deltas,
    pack_bpf_config,
    parse_bpftool_percpu_stats,
    parse_flowlet_pcap,
    parse_mptcp_netstat,
    parse_roce_hw_counters_text,
    traffic_pairs,
    treatments,
)


def make_sll2_pcap(path, records):
    """Build a minimal LINUX_SLL2 pcap containing outer IP-in-UDP encapped SPFL frames."""
    with open(path, "wb") as f:
        # Global header: little-endian, v2.4, snaplen 65535, LINKTYPE_LINUX_SLL2 (276)
        f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 276))
        for ifindex, ttl, outer_sport, flow_id, burst_id, seq in records:
            payload = SPFL_HEADER.pack(SPFL_MAGIC, flow_id, burst_id, 0, seq, 1234)
            inner_udp = struct.pack("!HHHH", 12345, 46000, 8 + len(payload), 0)
            inner_ip = struct.pack(
                "!BBHHHBBH4s4s",
                0x45,
                0,
                20 + len(inner_udp) + len(payload),
                0,
                0,
                64,
                17,
                0,
                b"\x0a\x00\x00\x01",
                b"\x0a\x00\x01\x01",
            )
            outer_udp = struct.pack(
                "!HHHH",
                outer_sport,
                OUTER_DPORT,
                8 + len(inner_ip) + len(inner_udp) + len(payload),
                0,
            )
            outer_ip = struct.pack(
                "!BBHHHBBH4s4s",
                0x45,
                0,
                20 + len(outer_udp) + len(inner_ip) + len(inner_udp) + len(payload),
                0,
                0,
                ttl,
                17,
                0,
                b"\x0a\x00\x00\x01",
                b"\x0a\x00\x01\x01",
            )
            sll2 = struct.pack("!HHIHBB8s", 0x0800, 0, ifindex, 1, 4, 6, b"\x00" * 8)
            frame = sll2 + outer_ip + outer_udp + inner_ip + inner_udp + payload
            f.write(struct.pack("<IIII", 0, 0, len(frame), len(frame)))
            f.write(frame)


class FlowletHarnessTests(unittest.TestCase):
    def test_bpf_config_abi_packing(self):
        raw = pack_bpf_config(
            MODE_FLOWLET, gap_ns=2_000_000, max_bytes=65536, seed=7, generation=3
        )
        self.assertEqual(len(raw), 64)
        self.assertEqual(
            BPF_CONFIG_FMT.unpack(raw),
            (
                2_000_000,
                65536,
                0,
                20_000_000,
                15_000_000,
                MODE_FLOWLET,
                0,
                7,
                3,
                OUTER_DPORT,
                0,
                0,
            ),
        )
        fc_raw = pack_bpf_config(
            MODE_FLOWCUT,
            max_bytes=131072,
            pause_ns=3_000_000,
            max_drain_ns=12_000_000,
            cooldown_ns=10_000_000,
            flags=FC_FLAG_ECN_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE,
            seed=9,
            generation=5,
        )
        self.assertEqual(len(fc_raw), 64)
        unpacked = BPF_CONFIG_FMT.unpack(fc_raw)
        self.assertEqual(unpacked[5], MODE_FLOWCUT)
        self.assertEqual(unpacked[6], FC_FLAG_ECN_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE)
        self.assertEqual(unpacked[2], 3_000_000)

    def test_parse_bpftool_percpu_formatted_and_raw(self):
        formatted = {
            "formatted": {
                "values": [
                    {
                        "cpu": 0,
                        "value": {
                            "tx_packets": 10,
                            "tx_bytes": 1000,
                            "gap_switches": 2,
                            "byte_switches": 1,
                            "per_pkt_switches": 0,
                            "rx_packets": 5,
                            "errors": 0,
                            "cut_armed": 3,
                            "cut_ack_drained": 2,
                            "cut_timeout": 1,
                            "ecn_ce_rx": 4,
                            "cong_triggers": 2,
                        },
                    },
                    {
                        "cpu": 1,
                        "value": {
                            "tx_packets": 20,
                            "tx_bytes": 2000,
                            "gap_switches": 3,
                            "byte_switches": 4,
                            "per_pkt_switches": 0,
                            "rx_packets": 15,
                            "errors": 0,
                            "cut_armed": 5,
                            "cut_ack_drained": 4,
                            "cut_timeout": 0,
                            "ecn_ce_rx": 6,
                            "cong_triggers": 1,
                        },
                    },
                ]
            }
        }
        got = parse_bpftool_percpu_stats(formatted)
        self.assertEqual(got["tx_packets"], 30)
        self.assertEqual(got["gap_switches"], 5)
        self.assertEqual(got["byte_switches"], 5)
        self.assertEqual(got["rx_packets"], 20)
        self.assertEqual(got["cut_armed"], 8)
        self.assertEqual(got["cut_ack_drained"], 6)
        self.assertEqual(got["cut_timeout"], 1)
        self.assertEqual(got["ecn_ce_rx"], 10)
        self.assertEqual(got["cong_triggers"], 3)

        raw_bytes = [
            f"0x{b:02x}"
            for b in BPF_STATS_FMT.pack(7, 700, 1, 2, 3, 4, 0, 11, 10, 1, 9, 5)
        ]
        got_raw = parse_bpftool_percpu_stats(
            {"values": [{"cpu": 0, "value": raw_bytes}]}
        )
        self.assertEqual(got_raw["tx_packets"], 7)
        self.assertEqual(got_raw["per_pkt_switches"], 3)
        self.assertEqual(got_raw["errors"], 0)
        self.assertEqual(got_raw["cut_armed"], 11)
        self.assertEqual(got_raw["cut_ack_drained"], 10)
        self.assertEqual(got_raw["ecn_ce_rx"], 9)
        self.assertEqual(got_raw["cong_triggers"], 5)

    def test_parse_mptcp_netstat(self):
        sample = (
            "TcpExt: SyncookiesSent\n"
            "TcpExt: 0\n"
            "MPTcpExt: MPCapableSYNTX MPJoinSynTx MPJoinAckRx\n"
            "MPTcpExt: 4 12 11\n"
        )
        parsed = parse_mptcp_netstat(sample)
        self.assertEqual(parsed["MPCapableSYNTX"], 4)
        self.assertEqual(parsed["MPJoinSynTx"], 12)
        self.assertEqual(parsed["MPJoinAckRx"], 11)

    def test_extract_bpf_prog_id(self):
        self.assertEqual(
            extract_bpf_prog_id(
                [
                    {"kind": "bpf"},
                    {"options": {"prog": {"id": 189, "name": "flowlet_egress"}}},
                ]
            ),
            189,
        )
        self.assertEqual(extract_bpf_prog_id([{"options": {"bpf": {"id": 42}}}]), 42)
        self.assertEqual(extract_bpf_prog_id([{"options": {"id": 99}}]), 99)

    def test_parse_flowlet_pcap_tracks_outer_sport_and_seq(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cap.pcap"
            make_sll2_pcap(
                p,
                [
                    (10, 63, 40001, 0, 0, 0),
                    (11, 63, 40002, 0, 1, 1),
                ],
            )
            found = {}
            parse_flowlet_pcap(
                p, router=0, indices={(0, 10): 100, (0, 11): 101}, found=found
            )
            self.assertEqual(found[(0, 0)], [(63, 0, 100, 40001, 0)])
            self.assertEqual(found[(0, 1)], [(63, 0, 101, 40002, 1)])

    def test_link_counter_deltas_conservation(self):
        before = {
            (0, 0, 1): {"tx_bytes": 100, "tx_packets": 1, "qdisc_drops": 0},
            (0, 1, 0): {"tx_bytes": 200, "tx_packets": 2, "qdisc_drops": 1},
        }
        after = {
            (0, 0, 1): {"tx_bytes": 12_500_100, "tx_packets": 10001, "qdisc_drops": 5},
            (0, 1, 0): {"tx_bytes": 200, "tx_packets": 2, "qdisc_drops": 1},
        }
        m = link_counter_deltas(
            before, after, elapsed_s=1.0, link_rate_bps=100_000_000.0
        )
        self.assertAlmostEqual(m["peak_utilization"], 1.0, places=4)
        self.assertEqual(m["total_fabric_tx_bytes"], 12_500_000)
        self.assertEqual(m["total_qdisc_drops"], 5)

    def test_aggregate_tcp_transport_uses_wall_clock_goodput(self):
        # Two short asynchronous flows that each burst at 100 Mbps for 0.1 s
        # during a 2.0 s cell must yield 10 Mbps wall-clock, not 200 Mbps.
        cli = [
            {
                "flows": [
                    {
                        "sent_bytes": 1_250_000,
                        "sent_bps": 100_000_000.0,
                        "tcp_info": {
                            "total_retrans": 2,
                            "reordering": 5,
                            "rtt_us": 4000,
                            "lost": 0,
                        },
                    },
                    {
                        "sent_bytes": 1_250_000,
                        "sent_bps": 100_000_000.0,
                        "tcp_info": {
                            "total_retrans": 3,
                            "reordering": 12,
                            "rtt_us": 6000,
                            "lost": 1,
                        },
                    },
                ]
            }
        ]
        srv = [
            {
                "received_bytes": 2_500_000,
                "goodput_bps": 200_000_000.0,
                "flows": [
                    {"goodput_bps": 100_000_000.0},
                    {"goodput_bps": 100_000_000.0},
                ],
            }
        ]
        got = aggregate_tcp_transport(cli, srv, elapsed_s=2.0)
        self.assertAlmostEqual(got["received_bps"], 10_000_000.0, places=2)
        self.assertAlmostEqual(got["sent_bps"], 10_000_000.0, places=2)
        self.assertAlmostEqual(got["sum_flow_goodput_bps"], 200_000_000.0, places=2)
        self.assertEqual(got["tcp_total_retrans"], 5)
        self.assertEqual(got["tcp_max_reordering"], 12)
        self.assertAlmostEqual(got["tcp_mean_rtt_us"], 5000.0)
        self.assertEqual(got["tcp_lost"], 1)

    def test_elephant_pairs_selects_vertex_disjoint_direct_neighbors(self):
        routers = [{"router": i} for i in range(8)]
        links = [
            {"a": {"router": 0}, "b": {"router": 1}},
            {"a": {"router": 0}, "b": {"router": 2}},
            {"a": {"router": 2}, "b": {"router": 3}},
            {"a": {"router": 4}, "b": {"router": 5}},
            {"a": {"router": 6}, "b": {"router": 7}},
        ]
        pairs = traffic_pairs(routers, "elephant-pairs", links)
        self.assertEqual(len(pairs), 4)
        endpoints = [r["router"] for s, d, _ in pairs for r in (s, d)]
        self.assertEqual(len(set(endpoints)), 8)
        self.assertTrue(all(heavy for _, _, heavy in pairs))

    def test_dctcp_mptcp_fallback_treatments(self):
        t = treatments()
        for name, expected_subflows in [
            ("flowcut-ecn-25ms", None),
            ("mptcp-4-ecn-25ms", 4),
            ("mptcp-8-ecn-25ms", 8),
        ]:
            self.assertIn(name, t)
            self.assertEqual(t[name]["mode"], MODE_FLOWCUT)
            self.assertEqual(t[name]["gap_ns"], 25_000_000)
            self.assertEqual(t[name]["max_bytes"], 0)
            self.assertEqual(t[name].get("mptcp_subflows"), expected_subflows)

    def test_host_routers_and_bipartite_traffic_pairs(self):
        manifest = {
            "routers": [
                {"router": 0, "host_namespace": "h0"},
                {"router": 1, "host_namespace": "h1"},
                {"router": 2, "host_namespace": "h2"},
                {"router": 3, "host_namespace": "h3"},
                {"router": 4},  # transit-only spine
                {"router": 5},  # transit-only spine
            ]
        }
        hr = host_routers(manifest)
        self.assertEqual([r["router"] for r in hr], [0, 1, 2, 3])
        # Bipartite links only connect leaves (0..3) to spines (4..5)
        clos_links = [
            {"a": {"router": a}, "b": {"router": b}} for a in range(4) for b in (4, 5)
        ]
        ep = traffic_pairs(hr, "elephant-pairs", clos_links)
        self.assertEqual(
            [(s["router"], d["router"]) for s, d, _ in ep], [(0, 1), (2, 3)]
        )
        ring = traffic_pairs(hr, "ring", clos_links)
        self.assertEqual(
            [(s["router"], d["router"]) for s, d, _ in ring],
            [(0, 1), (1, 2), (2, 3), (3, 0)],
        )

    def test_aggregate_tcp_transport_mice_fct_ring_and_intervals(self):
        cli = [
            {
                "flows": [
                    {
                        "sent_bytes": 1_000_000,
                        "sent_bps": 8_000_000.0,
                        "role": "elephant",
                        "interval_bytes": [500_000, 500_000],
                        "tcp_info": {
                            "total_retrans": 1,
                            "reordering": 2,
                            "rtt_us": 5000,
                            "lost": 0,
                        },
                    },
                    {
                        "sent_bytes": 131_072,
                        "sent_bps": 1_000_000.0,
                        "role": "mouse",
                        "sample_latencies_us": [4000, 8000, 12000, 20000],
                        "interval_bytes": [65_536, 65_536],
                        "tcp_info": {
                            "total_retrans": 0,
                            "reordering": 1,
                            "rtt_us": 4000,
                            "lost": 0,
                        },
                    },
                ]
            }
        ]
        srv = [
            {
                "received_bytes": 1_131_072,
                "goodput_bps": 9_000_000.0,
                "flows": [{"goodput_bps": 9_000_000.0}],
            }
        ]
        got = aggregate_tcp_transport(cli, srv, elapsed_s=2.0)
        self.assertEqual(got["mice_count"], 4)
        self.assertAlmostEqual(got["mice_fct_p50_ms"], 8.0)
        self.assertAlmostEqual(got["mice_fct_p99_ms"], 12.0)
        self.assertAlmostEqual(got["elephant_goodput_bps"], 4_000_000.0)
        self.assertEqual(len(got["interval_mbps"]), 2)
        self.assertAlmostEqual(got["interval_mbps"][0], 4.52, places=2)

    def test_build_strategy_map_adds_wcmp_variants_only_on_spraypoint_fabrics(self):
        sp_initial = {
            "strategy": {
                "kind": "spraypoint",
                "params": {"p": 2, "h": 2, "levels": 1, "design_degree": 6},
            }
        }
        smap = build_strategy_map(sp_initial)
        dag_strats = {
            f"{base}{suffix}"
            for base in (
                "spray_spf",
                "spray_slack1",
                "spray_bal",
                "spray_mara",
                "spray_maraspe",
                "spray_harm",
                "spray_srlg",
            )
            for suffix in (
                "",
                "_nd2",
                "_nd4",
                "_nd8",
                "_nd16",
                "_cap_d2",
                "_cap_d4",
                "_cap_d8",
                "_cap_d16",
                "_ad",
                "_adp",
                "_cap_adp",
            )
        }
        self.assertEqual(
            set(smap),
            {
                "spf_ecmp",
                "wcmp",
                "wcmp_chernoff",
                "spray_spf_chernoff",
                "spray_spf_chernoff_noisy",
                "spraypoint",
                "spraypoint_d4",
                "spraypoint_u252_d4",
                "spraypoint_nd2",
                "spraypoint_nd3",
                "spraypoint_nd4",
                "spraypoint_nd6",
                "spraypoint_nd8",
                "spraypoint_nd16",
                "spraypoint_nd4p",
                "spraypoint_nd8p",
                "spraypoint_nd16p",
                "spraypoint_ad",
                "spraypoint_adp",
                "spraypoint_ad12",
                "spraypoint_w8",
                "spraypoint_w4",
            }
            | dag_strats,
        )
        self.assertTrue(is_adaptive_strategy(smap["spraypoint_ad"]))
        self.assertTrue(is_adaptive_strategy(smap["spraypoint_adp"]))
        self.assertTrue(is_adaptive_strategy(smap["spray_spf_ad"]))
        self.assertTrue(is_adaptive_strategy(smap["spray_spf_adp"]))
        self.assertTrue(is_adaptive_strategy(smap["spray_slack1_ad"]))
        self.assertTrue(is_adaptive_strategy(smap["spray_slack1_adp"]))
        self.assertTrue(is_adaptive_strategy(smap["spray_spf_cap_adp"]))
        self.assertFalse(is_adaptive_strategy(smap["spray_spf_cap_d2"]))
        self.assertFalse(is_adaptive_strategy(smap["wcmp"]))
        self.assertEqual(smap["wcmp"], {"kind": "wcmp"})
        self.assertEqual(
            smap["spray_spf_cap_d2"]["weights"],
            {"mode": "capacity_hop_decay", "max_weight": 252, "decay": 2},
        )
        self.assertFalse(is_adaptive_strategy(smap["spray_spf"]))
        self.assertFalse(is_adaptive_strategy(smap["spray_slack1_nd8"]))
        self.assertEqual(smap["spray_spf_adp"]["kind"], "spray_dag")
        self.assertEqual(smap["spray_spf_adp"]["dag"], {"mode": "shortest_path_dag"})
        self.assertEqual(smap["spray_slack1_adp"]["dag"], {"mode": "slack1_dag"})
        self.assertEqual(
            smap["spray_bal_adp"]["dag"],
            {"mode": "balanced_spf_dag", "max_fanout": 2},
        )
        self.assertTrue(smap["spraypoint_adp"]["weights"]["prune_subquantum"])
        self.assertTrue(smap["spraypoint_nd16p"]["weights"]["prune_subquantum"])
        self.assertTrue(is_adaptive_strategy(smap["spraypoint_ad12"]))
        self.assertFalse(is_adaptive_strategy(smap["spraypoint_nd4"]))
        self.assertFalse(is_adaptive_strategy(smap["spraypoint_nd16p"]))
        self.assertFalse(is_adaptive_strategy(smap["spf_ecmp"]))
        self.assertEqual(smap["spraypoint_d4"]["kind"], "spraypoint_weighted")
        self.assertEqual(
            smap["spraypoint_d4"]["weights"],
            {"mode": "hop_decay", "max_weight": 16, "decay": 4},
        )
        self.assertEqual(
            smap["spraypoint_nd4"]["weights"],
            {"mode": "normalized_hop_decay", "max_weight": 252, "decay": 4},
        )
        self.assertEqual(
            smap["spraypoint_w8"]["weights"],
            {"mode": "shortest_bias", "shortest": 8, "detour": 1},
        )
        clos_initial = {"strategy": {"kind": "spf_ecmp"}}
        self.assertEqual(
            set(build_strategy_map(clos_initial)),
            {
                "spf_ecmp",
                "wcmp",
                "wcmp_chernoff",
                "spray_spf_chernoff",
                "spray_spf_chernoff_noisy",
            }
            | dag_strats,
        )

    def test_aggregate_tcp_transport_phase_shift_breakdown(self):
        cli = [
            {
                "flows": [
                    {
                        "role": "phase1_hotspot",
                        "sent_bytes": 100_000_000,
                        "sent_bps": 200_000_000.0,
                        "tcp_info": None,
                    },
                    {
                        "role": "phase2_diffuse",
                        "sent_bytes": 150_000_000,
                        "sent_bps": 300_000_000.0,
                        "tcp_info": None,
                    },
                    {
                        "role": "phase3_hotspot",
                        "sent_bytes": 110_000_000,
                        "sent_bps": 220_000_000.0,
                        "tcp_info": None,
                    },
                ]
            }
        ]
        srv = [
            {"received_bytes": 360_000_000, "goodput_bps": 240_000_000.0, "flows": []}
        ]
        got = aggregate_tcp_transport(cli, srv, elapsed_s=12.0)
        self.assertAlmostEqual(got["phase1_hotspot_bps"], 200_000_000.0)
        self.assertAlmostEqual(got["phase2_diffuse_bps"], 300_000_000.0)
        self.assertAlmostEqual(got["phase3_hotspot_bps"], 220_000_000.0)

    def test_roce_hw_counters_and_treatments(self):
        before = parse_roce_hw_counters_text(
            "sent_pkts 100\nrcvd_pkts 95\nout_of_sequence 2\nrcvd_seq_err 1\n"
        )
        after = parse_roce_hw_counters_text(
            "sent_pkts 1100\nrcvd_pkts 1095\nout_of_sequence 12\nrcvd_seq_err 4\nduplicate_request 9\n"
        )
        delta = diff_roce_hw_counters(before, after)
        self.assertEqual(delta["sent_pkts"], 1000)
        self.assertEqual(delta["rcvd_pkts"], 1000)
        self.assertEqual(delta["out_of_sequence"], 10)
        self.assertEqual(delta["rcvd_seq_err"], 3)
        self.assertEqual(delta["duplicate_request"], 9)
        from_json = parse_roce_hw_counters_text(
            '[{"ifname":"rxe_h0","port":1,"sent_pkts":42,"rcvd_seq_err":2}]'
        )
        self.assertEqual(from_json["sent_pkts"], 42)
        self.assertEqual(from_json["rcvd_seq_err"], 2)
        self.assertNotIn("port", from_json)

        t = treatments()
        self.assertEqual(t["roce-4qp-flowcut-cnp"]["qps_per_flow"], 4)
        self.assertTrue(t["roce-4qp-flowcut-cnp"]["roce"])
        self.assertTrue(t["roce-4qp-flowcut-cnp"]["flags"] & FC_FLAG_ROCE_CNP_PACING)
        for name, expected_qps in [
            ("roce-1qp-escape", 1),
            ("roce-4qp-escape", 4),
            ("roce-8qp-escape", 8),
        ]:
            self.assertIn(name, t)
            self.assertEqual(t[name]["mode"], MODE_FLOWCUT)
            self.assertEqual(t[name]["gap_ns"], 0)
            self.assertEqual(t[name]["max_bytes"], 0)
            self.assertEqual(t[name]["cooldown_ns"], 50_000_000)
            self.assertEqual(t[name]["qps_per_flow"], expected_qps)
            self.assertTrue(t[name]["roce"])
            self.assertTrue(t[name]["flags"] & FC_FLAG_ECN_TRIGGER)
            self.assertTrue(t[name]["flags"] & FC_FLAG_ROCE_CNP_PACING)
        md = format_summary(
            {
                "linkRateMbps": 25,
                "linkDelayMs": 1,
                "queueLimitBytes": 64000,
                "smoke": False,
                "profile": "roce-smoke",
                "ecnCeThresholdUs": 1000,
            },
            {
                "roce_verify": {
                    "cut_armed": 5,
                    "cut_ack_drained": 5,
                    "rcvd_seq_err": 0,
                    "out_of_sequence": 0,
                }
            },
            [],
            kernel_version="7.3.7",
        )
        self.assertIn("kernel `7.3.7`", md)
        self.assertIn("RoCEv2 (`rdma_rxe`) BTH FlowCut Verification", md)

    def test_moe_traffic_pairs_and_alltoall_aggregation(self):
        routers = [{"router": i} for i in range(24)]
        moe8 = traffic_pairs(routers, "moe-8")
        self.assertEqual(len(moe8), 24 * 8)
        by_src = {}
        for s, d, heavy in moe8:
            self.assertNotEqual(s["router"], d["router"])
            by_src.setdefault(s["router"], []).append((d["router"], heavy))
        self.assertEqual(len(by_src), 24)
        for src_id, entries in by_src.items():
            dsts = [d for d, _ in entries]
            self.assertEqual(len(set(dsts)), 8, f"duplicate MoE expert for {src_id}")
            self.assertEqual(sum(1 for _, h in entries if h), 1)

        cli = [
            {
                "flows": [
                    {
                        "role": "moe",
                        "sent_bytes": 491_520,
                        "sent_bps": 4_000_000.0,
                        "chunks_sent": 6,
                        "elapsed_ms": 980,
                        "sample_latencies_us": [150_000, 160_000, 170_000, 210_000],
                        "tcp_info": None,
                    },
                    {
                        "role": "moe",
                        "sent_bytes": 196_608,
                        "sent_bps": 1_600_000.0,
                        "chunks_sent": 6,
                        "elapsed_ms": 1020,
                        "sample_latencies_us": [150_000, 160_000, 170_000, 210_000],
                        "tcp_info": None,
                    },
                ]
            }
        ]
        srv = [{"received_bytes": 688_128, "goodput_bps": 5_600_000.0, "flows": []}]
        got = aggregate_tcp_transport(cli, srv, elapsed_s=1.1)
        self.assertEqual(got["moe_barrier_ms"], 1020)
        self.assertEqual(got["moe_rounds_min"], 6)
        self.assertAlmostEqual(got["moe_step_p50_ms"], 160.0)
        self.assertAlmostEqual(got["moe_step_p95_ms"], 210.0)

    def test_physical_ring_finds_hamiltonian_cycle_and_clos_fallback(self):
        from flowlet import find_physical_ring

        # 8-node circulant degree-4 graph with non-sequential chords (0-2, 0-5, ...)
        # where sequential 0->1 is NOT an edge, so only non-trivial Hamiltonian cycle works.
        perm = [0, 3, 6, 1, 4, 7, 2, 5]
        links = []
        seen_edges = set()
        for i in range(8):
            for step in (1, 2):
                u = perm[i]
                v = perm[(i + step) % 8]
                e = (min(u, v), max(u, v))
                if e not in seen_edges:
                    seen_edges.add(e)
                    links.append(
                        {"id": len(links), "a": {"router": e[0]}, "b": {"router": e[1]}}
                    )
        routers = [{"router": i} for i in range(8)]
        cyc = find_physical_ring(routers, links)
        self.assertIsNotNone(cyc)
        self.assertEqual(len(cyc), 8)
        edge_set = {
            (
                min(lnk["a"]["router"], lnk["b"]["router"]),
                max(lnk["a"]["router"], lnk["b"]["router"]),
            )
            for lnk in links
        }
        seen_src = set()
        for s, d, heavy in cyc:
            self.assertTrue(heavy)
            u, v = s["router"], d["router"]
            seen_src.add(u)
            self.assertIn((min(u, v), max(u, v)), edge_set)
        self.assertEqual(len(seen_src), 8)

        # Bipartite Clos links (hosts 0..7 only connect to spines 8..9) must return None
        # from find_physical_ring and fall back cleanly to sequential ring in traffic_pairs.
        clos_links = [
            {"id": i * 2 + sp, "a": {"router": i}, "b": {"router": 8 + sp}}
            for i in range(8)
            for sp in range(2)
        ]
        self.assertIsNone(find_physical_ring(routers, clos_links))
        fallback = traffic_pairs(routers, "physical-ring", clos_links)
        self.assertEqual(
            [(s["router"], d["router"]) for s, d, _ in fallback],
            [(i, (i + 1) % 8) for i in range(8)],
        )

    def test_build_chernoff_sketches_per_qp_and_workload_fidelity(self):
        from flowlet import build_chernoff_sketches

        initial_inp = {"hosts": [{"id": i, "router": i} for i in range(8)]}
        routers = [{"router": i} for i in range(8)]
        pairs = traffic_pairs(routers, "skewed-permutation")

        # 1-QP bulk write: n_eff = 1 (`sum_d=100, sum_d2=10000`), omits `elastic_streams`,
        # and does not inject fake 4x skew onto equal-throttle bulk write pairs.
        sk_1qp = build_chernoff_sketches(
            initial_inp, pairs, 1, "roce-write-bulk", elastic_streams=1
        )
        self.assertEqual(len(sk_1qp), 8)
        for item in sk_1qp:
            self.assertEqual(item["sum_d"], 100)
            self.assertEqual(item["sum_d2"], 10_000)
            self.assertNotIn("elastic_streams", item)

        # 4-QP bulk write: per-QP moments (`sum_d=100, sum_d2=2500` => n_eff = 4);
        # default omits `elastic_streams`, and explicit `elastic_streams=4` serializes cleanly.
        sk_4qp = build_chernoff_sketches(initial_inp, pairs, 4, "roce-write")
        self.assertEqual(len(sk_4qp), 8)
        for item in sk_4qp:
            self.assertEqual(item["sum_d"], 100)
            self.assertEqual(item["sum_d2"], 2_500)
            self.assertNotIn("elastic_streams", item)

        sk_4qp_capped = build_chernoff_sketches(
            initial_inp, pairs, 4, "roce-write", elastic_streams=4
        )
        for item in sk_4qp_capped:
            self.assertEqual(item["elastic_streams"], 4)

        # Mixed FCT: only the 4 heavy pairs carry bulk elephants (+ sparse mice background).
        sk_mix = build_chernoff_sketches(
            initial_inp, pairs, 1, "roce-mixed-fct", elastic_streams=1
        )
        heavy_srcs = {s["router"] for s, _, h in pairs if h}
        for item in sk_mix:
            if item["sum_d"] >= 400:
                self.assertIn(item["src_router"], heavy_srcs)


if __name__ == "__main__":
    unittest.main()
