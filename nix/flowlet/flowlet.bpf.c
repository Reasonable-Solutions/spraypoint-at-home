/* SPDX-License-Identifier: MIT */
/* Host-side tc eBPF IP-in-UDP flowlet & FlowCut entropy shim (TCP + RoCEv2).
 *
 * Always returns TC_ACT_OK (no bpf_redirect); routers use their unmodified
 * Linux FIB tables and native L4 ECMP/WCMP hashing over the outer UDP sport.
 *
 * Supports:
 * - Linux 6.x classic RFC 3168 TCP ECN (`ECE`) and Linux 7.x Accurate ECN
 *   (`AccECN` 3-bit modulo-8 `ACE` packet-CE counter in `(AE, CWR, ECE)`).
 * - IBTA RoCEv2 (`UDP dport = 4791`): parses 12-byte InfiniBand `BTH`
 *   (`opcode`, 24-bit `PSN`) and 4-byte `AETH` syndromes so `MODE_FLOWCUT`
 *   performs PSN-drained path cuts (`ack_psn >= cut_psn` via `sch_fq` EDT)
 *   triggered by returning RoCEv2 `CNP` (`0x81`), `BECN`, or `PSN Seq Err`
 *   NAK (`0x60`) frames, plus optional CNP-driven EDT pacing for `rdma_rxe`.
 */
#include <linux/bpf.h>
#include <linux/if_ether.h>
#include <linux/in.h>
#include <linux/ip.h>
#include <linux/pkt_cls.h>
#include <linux/tcp.h>
#include <linux/udp.h>
#include <stddef.h>
#include <bpf/bpf_endian.h>
#include <bpf/bpf_helpers.h>

#define FLOWLET_OUTER_DPORT_DEFAULT 4799
#define ROCE_V2_UDP_DPORT 4791

#define IB_OPCODE_RC_ACK   0x11u
#define IB_OPCODE_CNP_BASE 0x80u
#define IB_OPCODE_CNP      0x81u

#define MODE_PASSTHROUGH 0u
#define MODE_STATIC      1u
#define MODE_FLOWLET     2u
#define MODE_PER_PACKET  3u
#define MODE_FLOWCUT     4u

#define FC_FLAG_ECN_TRIGGER     (1u << 0)
#define FC_FLAG_DUPACK_TRIGGER  (1u << 1)
#define FC_FLAG_ADAPTIVE_PAUSE  (1u << 2)
#define FC_FLAG_ROCE_CNP_PACING (1u << 3)

#define FC_ACTIVE   0u
#define FC_DRAINING 1u

#define LINEAR_TCP_LEN  (sizeof(struct ethhdr) + sizeof(struct iphdr) + sizeof(struct tcphdr))
#define LINEAR_ROCE_LEN (sizeof(struct ethhdr) + sizeof(struct iphdr) + sizeof(struct udphdr) + 16u)
#define DEFAULT_MAX_DRAIN_NS 20000000ULL /* 20 ms upper bound on FlowCut EDT pause */
#define MIN_ADAPTIVE_PAUSE_NS 2000000ULL /* 2 ms floor for adaptive RTT pause */

struct flowlet_config {
  __u64 gap_ns;
  __u64 max_bytes;
  __u64 pause_ns;     /* Fixed FlowCut EDT pause, or minimum pause when adaptive */
  __u64 max_drain_ns; /* Upper bound on FlowCut drain before timeout fallback */
  __u64 cooldown_ns;  /* Minimum interval between congestion-triggered cuts */
  __u32 mode;
  __u32 flags;
  __u32 seed;
  __u32 generation;
  __u16 outer_dport;
  __u16 pad;
  __u32 pad2;
};

struct flow_key {
  __u32 saddr;
  __u32 daddr;
  __u16 sport;
  __u16 dport;
  __u8 proto;
  __u8 pad[3];
};

struct flow_state {
  __u64 last_ns;
  __u64 bytes_in_flowlet;
  __u64 drain_until_ns;
  __u64 last_edt_ns;
  __u64 last_cut_ns;
  __u64 rtt_probe_ns;
  __u64 est_rtt_ns;
  __u64 cnp_gap_ns;
  __u64 last_cnp_ns;
  __u32 flowlet_id;
  __u32 generation;
  __u32 max_seq_sent;
  __u32 cut_seq;
  __u32 rtt_probe_seq;
  __u32 last_ack_seq;
  __u8 fc_state;
  __u8 cong_pending;
  __u8 dup_acks;
  __u8 seq_initialized;
  __u8 accecn_mode;
  __u8 ace_initialized;
  __u8 last_ace;
  __u8 roce_becn_pending;
};

struct flowlet_stats {
  __u64 tx_packets;
  __u64 tx_bytes;
  __u64 gap_switches;
  __u64 byte_switches;
  __u64 per_pkt_switches;
  __u64 rx_packets;
  __u64 errors;
  __u64 cut_armed;
  __u64 cut_ack_drained;
  __u64 cut_timeout;
  __u64 ecn_ce_rx;
  __u64 cong_triggers;
};

_Static_assert(sizeof(struct flowlet_config) == 64, "flowlet_config ABI size");
_Static_assert(sizeof(struct flowlet_stats) == 96, "flowlet_stats ABI size");

struct {
  __uint(type, BPF_MAP_TYPE_ARRAY);
  __uint(max_entries, 1);
  __type(key, __u32);
  __type(value, struct flowlet_config);
} config_map SEC(".maps");

struct {
  __uint(type, BPF_MAP_TYPE_LRU_HASH);
  __uint(max_entries, 65536);
  __type(key, struct flow_key);
  __type(value, struct flow_state);
} flow_map SEC(".maps");

struct {
  __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
  __uint(max_entries, 1);
  __type(key, __u32);
  __type(value, struct flowlet_stats);
} stats_map SEC(".maps");

static __always_inline __u64 mix64(__u64 x) {
  x += 0x9e3779b97f4a7c15ULL;
  x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
  x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
  return x ^ (x >> 31);
}

static __always_inline __u16 flowlet_sport(const struct flow_key *k,
                                           __u32 flowlet_id,
                                           __u32 seed) {
  __u64 h = mix64((__u64)seed ^ ((__u64)flowlet_id << 32));
  h = mix64(h ^ (((__u64)k->saddr << 32) | k->daddr));
  h = mix64(h ^ (((__u64)k->sport << 48) | ((__u64)k->dport << 32) | k->proto));
  return (__u16)(0x8000u | (h & 0x7fffu));
}

static __always_inline int seq_geq(__u32 a, __u32 b) {
  return (__s32)(a - b) >= 0;
}

static __always_inline int seq_gt(__u32 a, __u32 b) {
  return (__s32)(a - b) > 0;
}

/* 24-bit modular InfiniBand PSN comparisons. */
static __always_inline int psn_geq(__u32 a, __u32 b) {
  return (__s32)((a - b) << 8) >= 0;
}

static __always_inline int psn_gt(__u32 a, __u32 b) {
  return (__s32)((a - b) << 8) > 0;
}

/* Extract RFC 9768 3-bit AccECN ACE field `(AE, CWR, ECE)` from TCP header. */
static __always_inline __u8 tcp_extract_ace(const struct tcphdr *tcph) {
  const __u8 *raw = (const __u8 *)tcph;
  __u8 ae = raw[12] & 0x01u;
  __u8 cwr_ece = (raw[13] >> 6) & 0x03u;
  return (__u8)((ae << 2) | cwr_ece);
}

static __always_inline __sum16 ipv4_checksum(const struct iphdr *iph) {
  const __u16 *words = (const __u16 *)iph;
  __u32 sum = 0;
#pragma unroll
  for (int i = 0; i < 10; i++) {
    sum += words[i];
  }
  sum = (sum & 0xffffu) + (sum >> 16);
  sum = (sum & 0xffffu) + (sum >> 16);
  return (__sum16)(~sum);
}

static __always_inline __u64 compute_drain_pause(const struct flowlet_config *cfg,
                                                 const struct flow_state *st) {
  __u64 max_d = cfg->max_drain_ns ? cfg->max_drain_ns : DEFAULT_MAX_DRAIN_NS;
  __u64 p = cfg->pause_ns;
  if (cfg->flags & FC_FLAG_ADAPTIVE_PAUSE) {
    __u64 floor = p ? p : MIN_ADAPTIVE_PAUSE_NS;
    p = st->est_rtt_ns ? st->est_rtt_ns : floor;
    if (p < floor) {
      p = floor;
    }
  }
  if (p > max_d) {
    p = max_d;
  }
  return p;
}

SEC("tc/egress")
int flowlet_egress(struct __sk_buff *skb) {
  __u32 zero = 0;
  struct flowlet_config *cfg = bpf_map_lookup_elem(&config_map, &zero);
  if (!cfg || cfg->mode == MODE_PASSTHROUGH) {
    return TC_ACT_OK;
  }

  void *data = (void *)(long)skb->data;
  void *data_end = (void *)(long)skb->data_end;

  struct ethhdr *eth = data;
  if ((void *)(eth + 1) > data_end) {
    return TC_ACT_OK;
  }
  if (eth->h_proto != bpf_htons(ETH_P_IP)) {
    return TC_ACT_OK;
  }

  struct iphdr *iph = (struct iphdr *)(eth + 1);
  if ((void *)(iph + 1) > data_end) {
    return TC_ACT_OK;
  }
  if (iph->version != 4 || iph->ihl != 5) {
    return TC_ACT_OK;
  }

  __u8 proto = iph->protocol;
  if (proto != IPPROTO_TCP && proto != IPPROTO_UDP) {
    return TC_ACT_OK;
  }

  if (proto == IPPROTO_TCP && data + LINEAR_TCP_LEN > data_end) {
    if (skb->len >= LINEAR_TCP_LEN) {
      if (bpf_skb_pull_data(skb, LINEAR_TCP_LEN) < 0) {
        return TC_ACT_OK;
      }
      data = (void *)(long)skb->data;
      data_end = (void *)(long)skb->data_end;
      eth = data;
      iph = (struct iphdr *)(eth + 1);
      if ((void *)(iph + 1) > data_end) {
        return TC_ACT_OK;
      }
    }
  }

  __u16 *ports = (__u16 *)(iph + 1);
  if ((void *)(ports + 2) > data_end) {
    return TC_ACT_OK;
  }

  __u16 outer_dport = cfg->outer_dport ? cfg->outer_dport : FLOWLET_OUTER_DPORT_DEFAULT;
  __u16 sport = ports[0];
  __u16 dport = ports[1];
  if (proto == IPPROTO_UDP && dport == bpf_htons(outer_dport)) {
    return TC_ACT_OK;
  }

  /* Pull RoCEv2 BTH (12B) into linear skb data when UDP dport == 4791. */
  if (proto == IPPROTO_UDP && dport == bpf_htons(ROCE_V2_UDP_DPORT) &&
      data + LINEAR_ROCE_LEN > data_end && skb->len >= LINEAR_ROCE_LEN) {
    if (bpf_skb_pull_data(skb, LINEAR_ROCE_LEN) < 0) {
      return TC_ACT_OK;
    }
    data = (void *)(long)skb->data;
    data_end = (void *)(long)skb->data_end;
    eth = data;
    iph = (struct iphdr *)(eth + 1);
    if ((void *)(iph + 1) > data_end) {
      return TC_ACT_OK;
    }
    ports = (__u16 *)(iph + 1);
    if ((void *)(ports + 2) > data_end) {
      return TC_ACT_OK;
    }
  }

  __u32 saddr = iph->saddr;
  __u32 daddr = iph->daddr;
  __u8 inner_tos = iph->tos;
  __u16 inner_len = bpf_ntohs(iph->tot_len);
  if (inner_len < sizeof(struct iphdr) || inner_len > 65500u) {
    return TC_ACT_OK;
  }

  int has_tcp = 0;
  int tcp_is_ctrl = 0;
  int tcp_syn_accecn = 0;
  __u32 tcp_seq = 0;
  __u32 tcp_payload = 0;
  if (proto == IPPROTO_TCP) {
    struct tcphdr *tcph = (struct tcphdr *)(iph + 1);
    if ((void *)(tcph + 1) <= data_end) {
      __u32 tcp_hdr_len = (__u32)tcph->doff * 4u;
      if (tcp_hdr_len >= sizeof(struct tcphdr) &&
          inner_len >= sizeof(struct iphdr) + tcp_hdr_len) {
        has_tcp = 1;
        tcp_seq = bpf_ntohl(tcph->seq);
        tcp_payload = inner_len - sizeof(struct iphdr) - tcp_hdr_len;
        tcp_is_ctrl = tcph->syn || tcph->fin || tcph->rst;
        if (tcph->syn && !tcph->ack && tcp_extract_ace(tcph) == 7u) {
          tcp_syn_accecn = 1;
        }
      }
    }
  }

  int is_roce = 0;
  int roce_is_ctrl = 0;
  __u8 roce_opcode = 0;
  __u32 roce_psn = 0;
  struct udphdr *roce_udph = NULL;
  __u8 *roce_bth = NULL;
  if (proto == IPPROTO_UDP && dport == bpf_htons(ROCE_V2_UDP_DPORT)) {
    struct udphdr *uh = (struct udphdr *)(iph + 1);
    if ((void *)(uh + 1) <= data_end) {
      __u8 *bth = (__u8 *)(uh + 1);
      if ((void *)(bth + 12) <= data_end) {
        roce_opcode = bth[0];
        is_roce = 1;
        roce_udph = uh;
        roce_bth = bth;
        if (roce_opcode == IB_OPCODE_RC_ACK || roce_opcode == IB_OPCODE_CNP_BASE ||
            roce_opcode == IB_OPCODE_CNP) {
          roce_is_ctrl = 1;
        } else {
          roce_psn = ((__u32)bth[9] << 16) | ((__u32)bth[10] << 8) | (__u32)bth[11];
        }
      }
    }
  }

  struct flowlet_stats *stats = bpf_map_lookup_elem(&stats_map, &zero);
  struct flow_key key = {
      .saddr = saddr,
      .daddr = daddr,
      .sport = sport,
      .dport = dport,
      .proto = proto,
  };

  __u64 now = bpf_ktime_get_ns();
  __u32 flowlet_id = 0;
  __u64 target_edt = 0;

  /* Stamp BTH.BECN (ICRC-invariant bit 0x40 in bth[4]) on returning RoCEv2 ACKs
   * when responder ingress observed an RFC 6040 ECN CE mark on this QP.
   */
  if (cfg->mode == MODE_FLOWCUT && is_roce && roce_opcode == IB_OPCODE_RC_ACK &&
      roce_udph && roce_udph->check == 0 && roce_bth &&
      (void *)(roce_bth + 12) <= data_end) {
    struct flow_state *ctrl_st = bpf_map_lookup_elem(&flow_map, &key);
    if (ctrl_st && ctrl_st->generation == cfg->generation &&
        ctrl_st->roce_becn_pending) {
      ctrl_st->roce_becn_pending = 0u;
      roce_bth[4] |= 0x40u;
    }
  }

  /* Returning RoCEv2 ACK/CNP control frames keep flowlet_id = 0 and zero delay. */
  if (cfg->mode != MODE_STATIC && !(is_roce && roce_is_ctrl)) {
    struct flow_state *st = bpf_map_lookup_elem(&flow_map, &key);
    if (!st || st->generation != cfg->generation) {
      struct flow_state init = {
          .last_ns = now,
          .bytes_in_flowlet = inner_len,
          .flowlet_id = 0,
          .generation = cfg->generation,
          .max_seq_sent = has_tcp ? (tcp_seq + tcp_payload) : (is_roce ? roce_psn : 0u),
          .seq_initialized = ((has_tcp && tcp_payload > 0) || is_roce) ? 1u : 0u,
          .accecn_mode = tcp_syn_accecn ? 1u : 0u,
      };
      if (has_tcp && tcp_payload > 0 && !tcp_is_ctrl) {
        init.rtt_probe_seq = tcp_seq + tcp_payload;
        init.rtt_probe_ns = now;
      } else if (is_roce) {
        init.rtt_probe_seq = roce_psn | 0x80000000u;
        init.rtt_probe_ns = now;
      }
      bpf_map_update_elem(&flow_map, &key, &init, BPF_ANY);
      flowlet_id = 0;
    } else if (cfg->mode == MODE_PER_PACKET) {
      st->flowlet_id += 1;
      st->last_ns = now;
      st->bytes_in_flowlet = inner_len;
      flowlet_id = st->flowlet_id;
      if (stats) {
        stats->per_pkt_switches += 1;
      }
    } else if (cfg->mode == MODE_FLOWCUT && has_tcp) {
      __u32 seq_end = tcp_seq + tcp_payload;
      __u64 max_d = cfg->max_drain_ns ? cfg->max_drain_ns : DEFAULT_MAX_DRAIN_NS;
      if (tcp_syn_accecn) {
        st->accecn_mode = 1u;
      }

      /* Expire any drain window that hit its timeout fallback (e.g. packet loss). */
      if (st->fc_state == FC_DRAINING && now >= st->drain_until_ns) {
        st->fc_state = FC_ACTIVE;
        if (stats) {
          stats->cut_timeout += 1;
        }
      }

      /* Natural idle gap: old path has already drained. */
      int gap_hit = (cfg->gap_ns > 0) && (now >= st->last_ns) &&
                    ((now - st->last_ns) >= cfg->gap_ns);
      if (gap_hit) {
        st->fc_state = FC_ACTIVE;
        st->cong_pending = 0;
        st->flowlet_id += 1;
        st->bytes_in_flowlet = inner_len;
        st->last_cut_ns = now;
        if (stats) {
          stats->gap_switches += 1;
        }
      } else if (tcp_payload > 0 && !tcp_is_ctrl) {
        int byte_hit =
            (cfg->max_bytes > 0) && (st->bytes_in_flowlet >= cfg->max_bytes);
        int cong_hit = st->cong_pending != 0;

        if (st->fc_state == FC_ACTIVE && st->seq_initialized &&
            (byte_hit || cong_hit)) {
          __u64 pause = compute_drain_pause(cfg, st);
          st->cut_seq = st->max_seq_sent;
          st->flowlet_id += 1;
          st->bytes_in_flowlet = inner_len;
          st->cong_pending = 0;
          st->last_cut_ns = now;
          st->drain_until_ns = now + pause;
          st->fc_state = (pause > 0) ? FC_DRAINING : FC_ACTIVE;
          if (stats) {
            stats->cut_armed += 1;
            if (byte_hit) {
              stats->byte_switches += 1;
            }
          }
        } else {
          st->bytes_in_flowlet += inner_len;
        }

        /* Monotonic EDT pacing for post-cut data segments; retransmissions bypass. */
        if (st->fc_state == FC_DRAINING && seq_geq(tcp_seq, st->cut_seq) &&
            now < st->drain_until_ns) {
          target_edt = st->drain_until_ns;
        }
        if (st->last_edt_ns > target_edt && st->last_edt_ns > now) {
          target_edt = st->last_edt_ns;
        }
        if (target_edt > now + max_d) {
          target_edt = now + max_d;
        }
        if (target_edt > now) {
          st->last_edt_ns = target_edt;
        }

        /* Maintain per-flow high-water sequence and RTT probe. */
        if (!st->seq_initialized || seq_gt(seq_end, st->max_seq_sent)) {
          st->max_seq_sent = seq_end;
          st->seq_initialized = 1;
          if (st->rtt_probe_seq == 0) {
            st->rtt_probe_seq = seq_end;
            st->rtt_probe_ns = now;
          }
        }
      } else {
        st->bytes_in_flowlet += inner_len;
      }

      st->last_ns = now;
      flowlet_id = st->flowlet_id;
    } else if (cfg->mode == MODE_FLOWCUT && is_roce) {
      __u64 max_d = cfg->max_drain_ns ? cfg->max_drain_ns : DEFAULT_MAX_DRAIN_NS;
      int is_fresh_psn = !st->seq_initialized || psn_gt(roce_psn, st->max_seq_sent);

      if (st->fc_state == FC_DRAINING && now >= st->drain_until_ns) {
        st->fc_state = FC_ACTIVE;
        if (stats) {
          stats->cut_timeout += 1;
        }
      }

      int pipe_drained =
          st->dup_acks && psn_geq(st->last_ack_seq, st->max_seq_sent);
      int gap_hit = is_fresh_psn && pipe_drained && (cfg->gap_ns > 0) &&
                    (now >= st->last_ns) && ((now - st->last_ns) >= cfg->gap_ns);
      if (gap_hit) {
        st->fc_state = FC_ACTIVE;
        st->cong_pending = 0;
        st->cnp_gap_ns >>= 1;
        st->flowlet_id += 1;
        st->bytes_in_flowlet = inner_len;
        st->last_cut_ns = now;
        if (stats) {
          stats->gap_switches += 1;
        }
      } else if (is_fresh_psn) {
        int byte_hit =
            (cfg->max_bytes > 0) && (st->bytes_in_flowlet >= cfg->max_bytes);
        int cong_hit = st->cong_pending != 0;

        if (st->fc_state == FC_ACTIVE && st->seq_initialized &&
            (byte_hit || cong_hit)) {
          st->flowlet_id += 1;
          st->bytes_in_flowlet = inner_len;
          st->cong_pending = 0;
          st->cnp_gap_ns >>= 1;
          st->last_cut_ns = now;
          if (pipe_drained) {
            /* All prior PSNs already ACKed: cut immediately with zero hold. */
            st->fc_state = FC_ACTIVE;
            if (stats) {
              stats->cut_armed += 1;
              stats->cut_ack_drained += 1;
              if (byte_hit) {
                stats->byte_switches += 1;
              }
            }
          } else {
            __u64 pause = compute_drain_pause(cfg, st);
            st->cut_seq = st->max_seq_sent;
            st->drain_until_ns = now + pause;
            st->fc_state = (pause > 0) ? FC_DRAINING : FC_ACTIVE;
            if (stats) {
              stats->cut_armed += 1;
              if (byte_hit) {
                stats->byte_switches += 1;
              }
            }
          }
        } else {
          st->bytes_in_flowlet += inner_len;
        }
      }

      /* Monotonic EDT pacing: PSN-drained FlowCut hold + optional CNP rate pacing.
       * Retransmissions (`!is_fresh_psn`) bypass drain holds so Go-Back-N never stalls.
       */
      if (is_fresh_psn) {
        __u64 base_edt = (st->last_edt_ns > now) ? st->last_edt_ns : now;
        if ((cfg->flags & FC_FLAG_ROCE_CNP_PACING) && st->cnp_gap_ns > 0) {
          target_edt = base_edt + st->cnp_gap_ns;
        }
        if (st->fc_state == FC_DRAINING && psn_gt(roce_psn, st->cut_seq) &&
            st->drain_until_ns > target_edt) {
          target_edt = st->drain_until_ns;
        }
        if (st->last_edt_ns > target_edt && st->last_edt_ns > now) {
          target_edt = st->last_edt_ns;
        }
        if (target_edt > now + max_d) {
          target_edt = now + max_d;
        }
        if (target_edt > now) {
          st->last_edt_ns = target_edt;
        }

        st->max_seq_sent = roce_psn;
        st->seq_initialized = 1u;
        if (st->rtt_probe_seq == 0) {
          st->rtt_probe_seq = roce_psn | 0x80000000u;
          st->rtt_probe_ns = now;
        }
      }

      st->last_ns = now;
      flowlet_id = st->flowlet_id;
    } else {
      int gap_hit = (cfg->gap_ns > 0) && (now >= st->last_ns) &&
                    ((now - st->last_ns) >= cfg->gap_ns);
      int size_hit =
          (cfg->max_bytes > 0) && (st->bytes_in_flowlet >= cfg->max_bytes);
      if (gap_hit) {
        st->flowlet_id += 1;
        st->bytes_in_flowlet = inner_len;
        if (stats) {
          stats->gap_switches += 1;
        }
      } else if (size_hit) {
        st->flowlet_id += 1;
        st->bytes_in_flowlet = inner_len;
        if (stats) {
          stats->byte_switches += 1;
        }
      } else {
        st->bytes_in_flowlet += inner_len;
      }
      st->last_ns = now;
      flowlet_id = st->flowlet_id;
    }
  }

  __u16 outer_sport = flowlet_sport(&key, flowlet_id, cfg->seed);
  const __u32 encap_len = sizeof(struct iphdr) + sizeof(struct udphdr);
  const __u64 encap_flags = BPF_F_ADJ_ROOM_ENCAP_L3_IPV4 |
                            BPF_F_ADJ_ROOM_ENCAP_L4_UDP |
                            BPF_F_ADJ_ROOM_FIXED_GSO;
  if (bpf_skb_adjust_room(skb, encap_len, BPF_ADJ_ROOM_MAC, encap_flags) < 0) {
    if (stats) {
      stats->errors += 1;
    }
    return TC_ACT_SHOT;
  }

  data = (void *)(long)skb->data;
  data_end = (void *)(long)skb->data_end;
  if (data + sizeof(struct ethhdr) + encap_len > data_end) {
    if (stats) {
      stats->errors += 1;
    }
    return TC_ACT_SHOT;
  }

  struct iphdr *outer_ip = (struct iphdr *)(data + sizeof(struct ethhdr));
  outer_ip->version = 4;
  outer_ip->ihl = 5;
  /* RFC 6040 outer ECN propagation so fabric fq_codel can mark CE. */
  outer_ip->tos = inner_tos & 0x03u;
  outer_ip->tot_len = bpf_htons((__u16)(inner_len + encap_len));
  outer_ip->id = 0;
  outer_ip->frag_off = 0;
  outer_ip->ttl = 64;
  outer_ip->protocol = IPPROTO_UDP;
  outer_ip->check = 0;
  outer_ip->saddr = saddr;
  outer_ip->daddr = daddr;
  outer_ip->check = ipv4_checksum(outer_ip);

  struct udphdr *outer_udp = (struct udphdr *)(outer_ip + 1);
  outer_udp->source = bpf_htons(outer_sport);
  outer_udp->dest = bpf_htons(outer_dport);
  outer_udp->len = bpf_htons((__u16)(inner_len + sizeof(struct udphdr)));
  outer_udp->check = 0;

  /* Clear any socket-derived skb->l4_hash so veth peers dissect outer_sport. */
  bpf_set_hash_invalid(skb);

  /* Apply FlowCut / CNP monotonic EDT delivery time for sch_fq pacing. */
  if (target_edt > 0) {
    __u64 cur_ts = skb->tstamp;
    if (cur_ts > target_edt) {
      target_edt = cur_ts;
    }
    bpf_skb_set_tstamp(skb, target_edt, BPF_SKB_CLOCK_MONOTONIC);
  }

  if (stats) {
    stats->tx_packets += 1;
    stats->tx_bytes += inner_len;
  }
  return TC_ACT_OK;
}

SEC("tc/ingress")
int flowlet_ingress(struct __sk_buff *skb) {
  void *data = (void *)(long)skb->data;
  void *data_end = (void *)(long)skb->data_end;

  struct ethhdr *eth = data;
  if ((void *)(eth + 1) > data_end) {
    return TC_ACT_OK;
  }
  if (eth->h_proto != bpf_htons(ETH_P_IP)) {
    return TC_ACT_OK;
  }

  struct iphdr *iph = (struct iphdr *)(eth + 1);
  if ((void *)(iph + 1) > data_end) {
    return TC_ACT_OK;
  }
  if (iph->version != 4 || iph->ihl != 5 || iph->protocol != IPPROTO_UDP) {
    return TC_ACT_OK;
  }

  struct udphdr *udph = (struct udphdr *)(iph + 1);
  if ((void *)(udph + 1) > data_end) {
    return TC_ACT_OK;
  }

  __u32 zero = 0;
  struct flowlet_config *cfg = bpf_map_lookup_elem(&config_map, &zero);
  __u16 outer_dport = (cfg && cfg->outer_dport) ? cfg->outer_dport : FLOWLET_OUTER_DPORT_DEFAULT;
  if (udph->dest != bpf_htons(outer_dport)) {
    return TC_ACT_OK;
  }

  __u8 outer_ecn = iph->tos & 0x03u;
  struct flowlet_stats *stats = bpf_map_lookup_elem(&stats_map, &zero);
  const int encap_len = (int)(sizeof(struct iphdr) + sizeof(struct udphdr));
  if (bpf_skb_adjust_room(skb, -encap_len, BPF_ADJ_ROOM_MAC, 0) < 0) {
    if (stats) {
      stats->errors += 1;
    }
    return TC_ACT_SHOT;
  }

  bpf_set_hash_invalid(skb);

  if (stats) {
    stats->rx_packets += 1;
  }

  /* Pull up to LINEAR_ROCE_LEN (58B >= LINEAR_TCP_LEN 54B) for TCP & RoCEv2 BTH+AETH. */
  data = (void *)(long)skb->data;
  data_end = (void *)(long)skb->data_end;
  __u32 want_len = (skb->len >= LINEAR_ROCE_LEN) ? LINEAR_ROCE_LEN : LINEAR_TCP_LEN;
  if (data + want_len > data_end && skb->len >= want_len) {
    if (bpf_skb_pull_data(skb, want_len) < 0) {
      return TC_ACT_OK;
    }
    data = (void *)(long)skb->data;
    data_end = (void *)(long)skb->data_end;
  }

  eth = data;
  if ((void *)(eth + 1) > data_end) {
    return TC_ACT_OK;
  }
  struct iphdr *inner_ip = (struct iphdr *)(eth + 1);
  if ((void *)(inner_ip + 1) > data_end) {
    return TC_ACT_OK;
  }
  if (inner_ip->version != 4 || inner_ip->ihl != 5) {
    return TC_ACT_OK;
  }

  /* RFC 6040 outer-to-inner ECN CE decap propagation.
   * For RoCEv2 (IBTA Annex A17), IP.ToS and IP.check are masked to 1s in the
   * trailing ICRC, so updating inner_ip->tos preserves ICRC integrity and
   * triggers native rdma_rxe CNP (0x81) generation!
   */
  if (outer_ecn == 0x03u && (inner_ip->tos & 0x03u) != 0u) {
    __u8 old_tos = inner_ip->tos;
    __u8 new_tos = old_tos | 0x03u;
    if (old_tos != new_tos) {
      __u16 old_w = bpf_htons((__u16)((0x45u << 8) | old_tos));
      __u16 new_w = bpf_htons((__u16)((0x45u << 8) | new_tos));
      inner_ip->tos = new_tos;
      bpf_l3_csum_replace(
          skb, sizeof(struct ethhdr) + offsetof(struct iphdr, check), old_w,
          new_w, 2);
      data = (void *)(long)skb->data;
      data_end = (void *)(long)skb->data_end;
      eth = data;
      inner_ip = (struct iphdr *)(eth + 1);
      if ((void *)(inner_ip + 1) > data_end) {
        return TC_ACT_OK;
      }
    }
    if (stats) {
      stats->ecn_ce_rx += 1;
    }
  }

  if (!cfg || cfg->mode != MODE_FLOWCUT) {
    return TC_ACT_OK;
  }

  /* Path 1: Returning RoCEv2 RC_ACKNOWLEDGE (0x11) or CNP (0x81) on UDP/4791. */
  if (inner_ip->protocol == IPPROTO_UDP) {
    struct udphdr *in_udp = (struct udphdr *)(inner_ip + 1);
    if ((void *)(in_udp + 1) > data_end ||
        in_udp->dest != bpf_htons(ROCE_V2_UDP_DPORT)) {
      return TC_ACT_OK;
    }
    const __u8 *bth = (const __u8 *)(in_udp + 1);
    if ((const void *)(bth + 12) > data_end) {
      return TC_ACT_OK;
    }
    __u8 opcode = bth[0];
    int is_cnp = (opcode == IB_OPCODE_CNP_BASE || opcode == IB_OPCODE_CNP) ||
                 ((bth[4] & 0x40u) != 0u);
    int is_ack = (opcode == IB_OPCODE_RC_ACK);
    if (!is_cnp && !is_ack) {
      /* Forward RoCEv2 request arriving at responder: record ECN CE so the
       * returning RC_ACKNOWLEDGE echoes BTH.BECN even on software rdma_rxe.
       */
      if (outer_ecn == 0x03u) {
        struct flow_key resp_key = {
            .saddr = inner_ip->daddr,
            .daddr = inner_ip->saddr,
            .sport = in_udp->source,
            .dport = in_udp->dest,
            .proto = IPPROTO_UDP,
        };
        struct flow_state *resp_st = bpf_map_lookup_elem(&flow_map, &resp_key);
        if (resp_st && resp_st->generation == cfg->generation) {
          resp_st->roce_becn_pending = 1u;
        } else {
          struct flow_state init = {
              .last_ns = bpf_ktime_get_ns(),
              .generation = cfg->generation,
              .roce_becn_pending = 1u,
          };
          bpf_map_update_elem(&flow_map, &resp_key, &init, BPF_ANY);
        }
      }
      return TC_ACT_OK;
    }

    /* In RoCEv2 both directions send to dport=4791 with matching symmetric QP sport. */
    struct flow_key rev = {
        .saddr = inner_ip->daddr,
        .daddr = inner_ip->saddr,
        .sport = in_udp->source,
        .dport = in_udp->dest,
        .proto = IPPROTO_UDP,
    };
    struct flow_state *st = bpf_map_lookup_elem(&flow_map, &rev);
    if (!st || st->generation != cfg->generation) {
      return TC_ACT_OK;
    }

    __u64 now = bpf_ktime_get_ns();
    int seq_nak = 0;

    if (is_ack) {
      __u32 ack_psn = ((__u32)bth[9] << 16) | ((__u32)bth[10] << 8) | (__u32)bth[11];
      int positive_ack = 1;
      if ((const void *)(bth + 16) <= data_end) {
        __u8 syndrome = bth[12];
        if ((syndrome >> 5) != 0u) {
          positive_ack = 0;
          if (syndrome == 0x60u) {
            seq_nak = 1; /* PSN Sequence Error NAK */
          }
        }
      }

      if (positive_ack) {
        if (!st->dup_acks || psn_gt(ack_psn, st->last_ack_seq)) {
          st->last_ack_seq = ack_psn;
          st->dup_acks = 1u;
        }
        if ((st->rtt_probe_seq & 0x80000000u) &&
            psn_geq(ack_psn, st->rtt_probe_seq & 0x00ffffffu) &&
            now >= st->rtt_probe_ns) {
          __u64 sample = now - st->rtt_probe_ns;
          if (sample > 0 && sample < 500000000ULL) {
            st->est_rtt_ns = st->est_rtt_ns
                                 ? ((st->est_rtt_ns * 7u + sample) >> 3)
                                 : sample;
          }
          st->rtt_probe_seq = 0;
        }

        if (st->fc_state == FC_DRAINING && psn_geq(ack_psn, st->cut_seq)) {
          st->fc_state = FC_ACTIVE;
          if (stats) {
            stats->cut_ack_drained += 1;
          }
        }

        if ((cfg->flags & FC_FLAG_ROCE_CNP_PACING) && st->cnp_gap_ns > 0 &&
            now >= st->last_cnp_ns && (now - st->last_cnp_ns) >= 500000ULL) {
          st->cnp_gap_ns = (st->cnp_gap_ns > 20000ULL)
                               ? (st->cnp_gap_ns - (st->cnp_gap_ns >> 2) - 10000ULL)
                               : 0ULL;
        }
      }
    }

    if (is_cnp && (cfg->flags & FC_FLAG_ROCE_CNP_PACING)) {
      if (now >= st->last_cnp_ns && (now - st->last_cnp_ns) >= 500000ULL) {
        __u64 next_gap = st->cnp_gap_ns
                             ? (st->cnp_gap_ns + (st->cnp_gap_ns >> 2) + 25000ULL)
                             : 60000ULL;
        if (next_gap > 450000ULL) {
          next_gap = 450000ULL;
        }
        st->cnp_gap_ns = next_gap;
        st->last_cnp_ns = now;
      }
    }

    if (st->fc_state == FC_ACTIVE && !st->cong_pending) {
      int cooldown_ok = (cfg->cooldown_ns == 0) ||
                        (now >= st->last_cut_ns &&
                         (now - st->last_cut_ns) >= cfg->cooldown_ns);
      int ecn_hit = (cfg->flags & FC_FLAG_ECN_TRIGGER) && is_cnp;
      int nak_hit = (cfg->flags & FC_FLAG_DUPACK_TRIGGER) && seq_nak;
      if (cooldown_ok && (ecn_hit || nak_hit)) {
        st->cong_pending = 1;
        if (stats) {
          stats->cong_triggers += 1;
        }
      }
    }
    return TC_ACT_OK;
  }

  /* Path 2: Returning TCP ACKs (classic RFC 3168 ECN + Linux 7.x AccECN). */
  if (inner_ip->protocol != IPPROTO_TCP) {
    return TC_ACT_OK;
  }

  struct tcphdr *tcph = (struct tcphdr *)(inner_ip + 1);
  if ((void *)(tcph + 1) > data_end || !tcph->ack) {
    return TC_ACT_OK;
  }

  struct flow_key rev = {
      .saddr = inner_ip->daddr,
      .daddr = inner_ip->saddr,
      .sport = tcph->dest,
      .dport = tcph->source,
      .proto = IPPROTO_TCP,
  };
  struct flow_state *st = bpf_map_lookup_elem(&flow_map, &rev);
  if (!st || st->generation != cfg->generation) {
    return TC_ACT_OK;
  }

  __u8 ace = tcp_extract_ace(tcph);
  if (tcph->syn) {
    /* SYN-ACK: RFC 3168 sets (AE,CWR,ECE)=(0,0,1) => ace==1; AccECN sets AE=1 or CWR=1. */
    if ((ace & 0x06u) != 0u) {
      st->accecn_mode = 1u;
      st->ace_initialized = 0u;
    } else {
      st->accecn_mode = 0u;
    }
    return TC_ACT_OK;
  }

  /* AE==1 never occurs in RFC 3168 post-SYN packets, catching mid-flow AccECN subflows. */
  if (!st->accecn_mode && (ace & 0x04u) != 0u) {
    st->accecn_mode = 1u;
    st->ace_initialized = 0u;
  }

  int ecn_ce_indicated = 0;
  if (st->accecn_mode) {
    if (!st->ace_initialized) {
      st->last_ace = ace;
      st->ace_initialized = 1u;
    } else {
      __u8 delta_ce = (ace - st->last_ace) & 0x07u;
      if (delta_ce >= 1u && delta_ce <= 4u) {
        st->last_ace = ace;
        ecn_ce_indicated = 1;
      }
    }
  } else {
    ecn_ce_indicated = tcph->ece ? 1 : 0;
  }

  __u64 now = bpf_ktime_get_ns();
  __u32 ack_seq = bpf_ntohl(tcph->ack_seq);
  __u16 inner_len = bpf_ntohs(inner_ip->tot_len);
  __u32 tcp_hdr_len = (__u32)tcph->doff * 4u;
  __u32 ack_payload =
      (tcp_hdr_len >= sizeof(struct tcphdr) &&
       inner_len >= sizeof(struct iphdr) + tcp_hdr_len)
          ? (inner_len - sizeof(struct iphdr) + 0u - tcp_hdr_len)
          : 0u;

  /* Update per-flow EWMA RTT estimate. */
  if (st->rtt_probe_seq != 0 && seq_geq(ack_seq, st->rtt_probe_seq) &&
      now >= st->rtt_probe_ns) {
    __u64 sample = now - st->rtt_probe_ns;
    if (sample > 0 && sample < 500000000ULL) {
      st->est_rtt_ns = st->est_rtt_ns ? ((st->est_rtt_ns * 7u + sample) >> 3) : sample;
    }
    st->rtt_probe_seq = 0;
  }

  /* Early FlowCut ACK-confirmed drain completion. */
  if (st->fc_state == FC_DRAINING && seq_geq(ack_seq, st->cut_seq)) {
    st->fc_state = FC_ACTIVE;
    if (stats) {
      stats->cut_ack_drained += 1;
    }
  }

  /* Track duplicate pure ACKs for congestion-triggered cuts. */
  if (ack_payload == 0 && ack_seq == st->last_ack_seq) {
    if (st->dup_acks < 255u) {
      st->dup_acks += 1;
    }
  } else {
    st->last_ack_seq = ack_seq;
    st->dup_acks = 0;
  }

  if (st->fc_state == FC_ACTIVE && !st->cong_pending) {
    int cooldown_ok = (cfg->cooldown_ns == 0) ||
                      (now >= st->last_cut_ns &&
                       (now - st->last_cut_ns) >= cfg->cooldown_ns);
    int ecn_hit = (cfg->flags & FC_FLAG_ECN_TRIGGER) && ecn_ce_indicated;
    int dup_hit = (cfg->flags & FC_FLAG_DUPACK_TRIGGER) && (st->dup_acks >= 3u);
    if (cooldown_ok && (ecn_hit || dup_hit)) {
      st->cong_pending = 1;
      st->dup_acks = 0;
      if (stats) {
        stats->cong_triggers += 1;
      }
    }
  }

  return TC_ACT_OK;
}

char LICENSE[] SEC("license") = "Dual MIT/GPL";
