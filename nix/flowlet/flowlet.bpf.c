/* SPDX-License-Identifier: MIT */
/* Host-side tc eBPF IP-in-UDP flowlet entropy shim.
 *
 * Always returns TC_ACT_OK (no bpf_redirect); routers use their unmodified
 * Linux FIB tables and native L4 ECMP hashing over the outer UDP source port.
 */
#include <linux/bpf.h>
#include <linux/if_ether.h>
#include <linux/in.h>
#include <linux/ip.h>
#include <linux/pkt_cls.h>
#include <linux/tcp.h>
#include <linux/udp.h>
#include <bpf/bpf_endian.h>
#include <bpf/bpf_helpers.h>

#define FLOWLET_OUTER_DPORT_DEFAULT 4799

#define MODE_PASSTHROUGH 0u
#define MODE_STATIC      1u
#define MODE_FLOWLET     2u
#define MODE_PER_PACKET  3u

struct flowlet_config {
  __u64 gap_ns;
  __u64 max_bytes;
  __u32 mode;
  __u32 seed;
  __u32 generation;
  __u16 outer_dport;
  __u16 pad;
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
  __u32 flowlet_id;
  __u32 generation;
};

struct flowlet_stats {
  __u64 tx_packets;
  __u64 tx_bytes;
  __u64 gap_switches;
  __u64 byte_switches;
  __u64 per_pkt_switches;
  __u64 rx_packets;
  __u64 errors;
};

_Static_assert(sizeof(struct flowlet_config) == 32, "flowlet_config ABI size");
_Static_assert(sizeof(struct flowlet_stats) == 56, "flowlet_stats ABI size");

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

  __u32 saddr = iph->saddr;
  __u32 daddr = iph->daddr;
  __u16 inner_len = bpf_ntohs(iph->tot_len);
  if (inner_len < sizeof(struct iphdr) || inner_len > 65500u) {
    return TC_ACT_OK;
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

  if (cfg->mode != MODE_STATIC) {
    struct flow_state *st = bpf_map_lookup_elem(&flow_map, &key);
    if (!st || st->generation != cfg->generation) {
      struct flow_state init = {
          .last_ns = now,
          .bytes_in_flowlet = inner_len,
          .flowlet_id = 0,
          .generation = cfg->generation,
      };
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
  outer_ip->tos = 0;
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
  return TC_ACT_OK;
}

char LICENSE[] SEC("license") = "Dual MIT/GPL";
