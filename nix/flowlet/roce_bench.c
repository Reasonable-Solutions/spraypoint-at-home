/* SPDX-License-Identifier: MIT */
/* Deterministic RoCEv2 (libibverbs RC RDMA WRITE) workload generator for
 * SprayPoint KVM fabric experiments. Supports 1..16 QPs per flow with
 * symmetric IPv6/GRH flow_label -> UDP sport hashing, ECN ECT(0) traffic class
 * marking, bulk / fixed-round AllReduce / RPC mice FCT modes, and canonical
 * JSON reporting compatible with spraypoint-flowlet-bench.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <endian.h>
#include <errno.h>
#include <fcntl.h>
#include <infiniband/verbs.h>
#include <inttypes.h>
#include <jansson.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define MAX_QPS_PER_FLOW 16
#define MAX_WINDOW_WQES  32
#define MAX_INTERVAL_SEC 600
#define CQ_DEPTH         256

struct roce_hello {
  uint8_t magic[4]; /* "SPRC" */
  uint32_t flow_id;
  uint32_t qps_per_flow;
  uint32_t mr_bytes;
  uint32_t ecn;
} __attribute__((packed));

struct roce_qp_wire {
  uint8_t gid[16];
  uint32_t qpn;
  uint32_t psn;
  uint32_t flow_label;
  uint32_t rkey;
  uint64_t vaddr;
} __attribute__((packed));

struct roce_done {
  uint8_t magic[4]; /* "DONE" */
  uint32_t qp_errors;
  uint64_t acked_bytes;
  uint64_t chunks_completed;
} __attribute__((packed));

struct roce_dev_info {
  struct ibv_context *ctx;
  struct ibv_pd *pd;
  int gid_index;
  union ibv_gid gid;
  enum ibv_mtu active_mtu;
};

static uint64_t mono_ns(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static void sleep_ns(uint64_t ns) {
  struct timespec req = {
      .tv_sec = (time_t)(ns / 1000000000ULL),
      .tv_nsec = (long)(ns % 1000000000ULL),
  };
  while (nanosleep(&req, &req) < 0 && errno == EINTR) {
  }
}

static bool file_exists(const char *path) {
  struct stat st;
  return path && path[0] != '\0' && stat(path, &st) == 0;
}

static int parse_ipv4_port(const char *spec, struct sockaddr_in *out) {
  const char *colon = strrchr(spec, ':');
  if (!colon || colon == spec) {
    return -1;
  }
  char ip_buf[64];
  size_t ip_len = (size_t)(colon - spec);
  if (ip_len >= sizeof(ip_buf)) {
    return -1;
  }
  memcpy(ip_buf, spec, ip_len);
  ip_buf[ip_len] = '\0';
  int port = atoi(colon + 1);
  if (port <= 0 || port > 65535) {
    return -1;
  }
  memset(out, 0, sizeof(*out));
  out->sin_family = AF_INET;
  out->sin_port = htons((uint16_t)port);
  if (inet_pton(AF_INET, ip_buf, &out->sin_addr) != 1) {
    return -1;
  }
  return 0;
}

static int write_all_fd(int fd, const void *buf, size_t len) {
  const uint8_t *p = (const uint8_t *)buf;
  size_t off = 0;
  while (off < len) {
    ssize_t n = send(fd, p + off, len - off, MSG_NOSIGNAL);
    if (n < 0) {
      if (errno == EINTR) {
        continue;
      }
      return -1;
    }
    if (n == 0) {
      return -1;
    }
    off += (size_t)n;
  }
  return 0;
}

static int read_exact_stoppable(int fd, void *buf, size_t len,
                                volatile int *stop_flag) {
  uint8_t *p = (uint8_t *)buf;
  size_t off = 0;
  while (off < len) {
    if (stop_flag && __atomic_load_n(stop_flag, __ATOMIC_RELAXED)) {
      return -1;
    }
    struct pollfd pfd = {.fd = fd, .events = POLLIN};
    int prc = poll(&pfd, 1, 100);
    if (prc < 0) {
      if (errno == EINTR) {
        continue;
      }
      return -1;
    }
    if (prc == 0) {
      continue;
    }
    ssize_t n = recv(fd, p + off, len - off, 0);
    if (n < 0) {
      if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) {
        continue;
      }
      return -1;
    }
    if (n == 0) {
      return -1;
    }
    off += (size_t)n;
  }
  return 0;
}

static bool gid_matches_ipv4(const union ibv_gid *gid, struct in_addr want_ip) {
  for (int i = 0; i < 10; i++) {
    if (gid->raw[i] != 0) {
      return false;
    }
  }
  if (gid->raw[10] != 0xff || gid->raw[11] != 0xff) {
    return false;
  }
  uint32_t gid_ip = 0;
  memcpy(&gid_ip, &gid->raw[12], 4);
  return gid_ip == want_ip.s_addr;
}

static int open_rocev2_device(const char *bind_ip, struct roce_dev_info *out) {
  struct in_addr want_ip;
  if (inet_pton(AF_INET, bind_ip, &want_ip) != 1) {
    fprintf(stderr, "invalid bind_ip: %s\n", bind_ip);
    return -1;
  }

  int num_devs = 0;
  struct ibv_device **dev_list = ibv_get_device_list(&num_devs);
  if (!dev_list || num_devs <= 0) {
    fprintf(stderr, "ibv_get_device_list found no RDMA devices for %s\n",
            bind_ip);
    if (dev_list) {
      ibv_free_device_list(dev_list);
    }
    return -1;
  }

  memset(out, 0, sizeof(*out));
  out->gid_index = -1;

  for (int d = 0; d < num_devs; d++) {
    struct ibv_context *ctx = ibv_open_device(dev_list[d]);
    if (!ctx) {
      continue;
    }
    struct ibv_port_attr pattr;
    if (ibv_query_port(ctx, 1, &pattr) != 0) {
      ibv_close_device(ctx);
      continue;
    }
    int best_gidx = -1;
    union ibv_gid best_gid;
    memset(&best_gid, 0, sizeof(best_gid));

    /* Query GID table via uverbs ioctl (works in netns-exclusive RDMA mode
     * where child-netns RDMA devices are not exposed in /sys/class/infiniband).
     */
    struct ibv_gid_entry entries[64];
    ssize_t ngids = ibv_query_gid_table(ctx, entries, 64, 0);
    if (ngids > 0) {
      for (ssize_t i = 0; i < ngids; i++) {
        if (entries[i].port_num == 1 &&
            entries[i].gid_type == IBV_GID_TYPE_ROCE_V2 &&
            gid_matches_ipv4(&entries[i].gid, want_ip)) {
          best_gidx = (int)entries[i].gid_index;
          best_gid = entries[i].gid;
          break;
        }
      }
    }
    if (best_gidx < 0) {
      for (int g = 0; g < pattr.gid_tbl_len; g++) {
        union ibv_gid cand;
        if (ibv_query_gid(ctx, 1, g, &cand) == 0 &&
            gid_matches_ipv4(&cand, want_ip)) {
          best_gidx = g;
          best_gid = cand;
          break;
        }
      }
    }

    if (best_gidx >= 0) {
      struct ibv_pd *pd = ibv_alloc_pd(ctx);
      if (!pd) {
        ibv_close_device(ctx);
        continue;
      }
      out->ctx = ctx;
      out->pd = pd;
      out->gid_index = best_gidx;
      out->gid = best_gid;
      out->active_mtu = pattr.active_mtu;
      break;
    }
    ibv_close_device(ctx);
  }

  ibv_free_device_list(dev_list);
  if (!out->ctx || out->gid_index < 0) {
    fprintf(stderr, "no RoCEv2 GID matching %s found\n", bind_ip);
    return -1;
  }
  return 0;
}

static void close_rocev2_device(struct roce_dev_info *dev) {
  if (dev->pd) {
    ibv_dealloc_pd(dev->pd);
    dev->pd = NULL;
  }
  if (dev->ctx) {
    ibv_close_device(dev->ctx);
    dev->ctx = NULL;
  }
}

static int connect_rc_qp(struct ibv_qp *qp, const struct roce_dev_info *dev,
                         uint32_t local_psn, const struct roce_qp_wire *peer,
                         bool ecn) {
  struct ibv_qp_attr attr;
  memset(&attr, 0, sizeof(attr));
  attr.qp_state = IBV_QPS_INIT;
  attr.pkey_index = 0;
  attr.port_num = 1;
  attr.qp_access_flags = IBV_ACCESS_LOCAL_WRITE | IBV_ACCESS_REMOTE_WRITE |
                         IBV_ACCESS_REMOTE_READ;
  int flags = IBV_QP_STATE | IBV_QP_PKEY_INDEX | IBV_QP_PORT |
              IBV_QP_ACCESS_FLAGS;
  if (ibv_modify_qp(qp, &attr, flags) != 0) {
    perror("ibv_modify_qp INIT");
    return -1;
  }

  enum ibv_mtu mtu = IBV_MTU_1024;
  if (dev->active_mtu < mtu) {
    mtu = dev->active_mtu;
  }

  memset(&attr, 0, sizeof(attr));
  attr.qp_state = IBV_QPS_RTR;
  attr.path_mtu = mtu;
  attr.dest_qp_num = ntohl(peer->qpn);
  attr.rq_psn = ntohl(peer->psn) & 0x00ffffffu;
  attr.max_dest_rd_atomic = 4;
  attr.min_rnr_timer = 12;
  attr.ah_attr.is_global = 1;
  attr.ah_attr.port_num = 1;
  memcpy(&attr.ah_attr.grh.dgid, peer->gid, 16);
  attr.ah_attr.grh.flow_label = ntohl(peer->flow_label) & 0x000fffffu;
  attr.ah_attr.grh.sgid_index = (uint8_t)dev->gid_index;
  attr.ah_attr.grh.hop_limit = 64;
  attr.ah_attr.grh.traffic_class = ecn ? 0x02u : 0x00u; /* ECT(0) when ECN */

  flags = IBV_QP_STATE | IBV_QP_AV | IBV_QP_PATH_MTU | IBV_QP_DEST_QPN |
          IBV_QP_RQ_PSN | IBV_QP_MAX_DEST_RD_ATOMIC | IBV_QP_MIN_RNR_TIMER;
  if (ibv_modify_qp(qp, &attr, flags) != 0) {
    perror("ibv_modify_qp RTR");
    return -1;
  }

  memset(&attr, 0, sizeof(attr));
  attr.qp_state = IBV_QPS_RTS;
  attr.sq_psn = local_psn & 0x00ffffffu;
  attr.timeout = 14; /* ~67 ms IB timer for multi-hop software rxe */
  attr.retry_cnt = 7;
  attr.rnr_retry = 7;
  attr.max_rd_atomic = 4;
  flags = IBV_QP_STATE | IBV_QP_TIMEOUT | IBV_QP_RETRY_CNT |
          IBV_QP_RNR_RETRY | IBV_QP_SQ_PSN | IBV_QP_MAX_QP_RD_ATOMIC;
  if (ibv_modify_qp(qp, &attr, flags) != 0) {
    perror("ibv_modify_qp RTS");
    return -1;
  }
  return 0;
}

static int cmp_u64(const void *a, const void *b) {
  uint64_t va = *(const uint64_t *)a;
  uint64_t vb = *(const uint64_t *)b;
  return (va > vb) - (va < vb);
}

static uint64_t percentile_u64(const uint64_t *sorted, size_t n, size_t pct) {
  if (n == 0) {
    return 0;
  }
  size_t idx = ((n - 1) * pct) / 100;
  return sorted[idx];
}

/* ---------------- Server implementation ---------------- */

struct srv_flow_result {
  uint32_t flow_id;
  uint64_t received_bytes;
  uint64_t chunks_received;
  uint64_t elapsed_ms;
  double goodput_bps;
  uint32_t qp_errors;
};

struct srv_shared {
  struct roce_dev_info *dev;
  volatile int stop_flag;
  pthread_mutex_t mu;
  struct srv_flow_result *results;
  size_t results_len;
  size_t results_cap;
};

struct srv_conn_arg {
  struct srv_shared *shared;
  int fd;
};

static void srv_record_result(struct srv_shared *sh,
                              const struct srv_flow_result *res) {
  pthread_mutex_lock(&sh->mu);
  if (sh->results_len == sh->results_cap) {
    size_t ncap = sh->results_cap ? sh->results_cap * 2 : 16;
    struct srv_flow_result * next =
        realloc(sh->results, ncap * sizeof(*sh->results));
    if (next) {
      sh->results = next;
      sh->results_cap = ncap;
    }
  }
  if (sh->results_len < sh->results_cap) {
    sh->results[sh->results_len++] = *res;
  }
  pthread_mutex_unlock(&sh->mu);
}

static void *srv_conn_worker(void *raw_arg) {
  struct srv_conn_arg *arg = (struct srv_conn_arg *)raw_arg;
  struct srv_shared *sh = arg->shared;
  int fd = arg->fd;
  free(arg);

  int one = 1;
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

  struct roce_hello hello;
  if (read_exact_stoppable(fd, &hello, sizeof(hello), &sh->stop_flag) < 0 ||
      memcmp(hello.magic, "SPRC", 4) != 0) {
    close(fd);
    return NULL;
  }

  uint32_t flow_id = ntohl(hello.flow_id);
  uint32_t qps = ntohl(hello.qps_per_flow);
  uint32_t mr_bytes = ntohl(hello.mr_bytes);
  bool ecn = ntohl(hello.ecn) != 0;
  if (qps == 0 || qps > MAX_QPS_PER_FLOW || mr_bytes < 4096 ||
      mr_bytes > (64u * 1024u * 1024u)) {
    close(fd);
    return NULL;
  }

  struct roce_qp_wire cli_qps[MAX_QPS_PER_FLOW];
  struct roce_qp_wire srv_qps[MAX_QPS_PER_FLOW];
  if (read_exact_stoppable(fd, cli_qps, qps * sizeof(cli_qps[0]),
                           &sh->stop_flag) < 0) {
    close(fd);
    return NULL;
  }

  void *mr_buf = NULL;
  if (posix_memalign(&mr_buf, 4096, mr_bytes) != 0 || !mr_buf) {
    close(fd);
    return NULL;
  }
  memset(mr_buf, 0, mr_bytes);

  struct ibv_mr *mr = ibv_reg_mr(
      sh->dev->pd, mr_buf, mr_bytes,
      IBV_ACCESS_LOCAL_WRITE | IBV_ACCESS_REMOTE_WRITE | IBV_ACCESS_REMOTE_READ);
  if (!mr) {
    free(mr_buf);
    close(fd);
    return NULL;
  }

  struct ibv_cq *cq = ibv_create_cq(sh->dev->ctx, 32, NULL, NULL, 0);
  if (!cq) {
    ibv_dereg_mr(mr);
    free(mr_buf);
    close(fd);
    return NULL;
  }

  struct ibv_qp *qp_objs[MAX_QPS_PER_FLOW] = {0};
  bool setup_ok = true;
  for (uint32_t q = 0; q < qps; q++) {
    struct ibv_qp_init_attr qia;
    memset(&qia, 0, sizeof(qia));
    qia.send_cq = cq;
    qia.recv_cq = cq;
    qia.qp_type = IBV_QPT_RC;
    qia.cap.max_send_wr = 16;
    qia.cap.max_recv_wr = 16;
    qia.cap.max_send_sge = 1;
    qia.cap.max_recv_sge = 1;
    qp_objs[q] = ibv_create_qp(sh->dev->pd, &qia);
    if (!qp_objs[q]) {
      setup_ok = false;
      break;
    }
    uint32_t srv_psn = ((flow_id * 257u + q * 17u + 0x2000u) & 0x00ffffffu);
    if (connect_rc_qp(qp_objs[q], sh->dev, srv_psn, &cli_qps[q], ecn) != 0) {
      setup_ok = false;
      break;
    }
    memset(&srv_qps[q], 0, sizeof(srv_qps[q]));
    memcpy(srv_qps[q].gid, sh->dev->gid.raw, 16);
    srv_qps[q].qpn = htonl(qp_objs[q]->qp_num);
    srv_qps[q].psn = htonl(srv_psn);
    srv_qps[q].flow_label = cli_qps[q].flow_label;
    srv_qps[q].rkey = htonl(mr->rkey);
    srv_qps[q].vaddr = htobe64((uint64_t)(uintptr_t)mr_buf);
  }

  if (setup_ok &&
      write_all_fd(fd, srv_qps, qps * sizeof(srv_qps[0])) == 0) {
    uint64_t t_start = mono_ns();
    struct roce_done done;
    if (read_exact_stoppable(fd, &done, sizeof(done), &sh->stop_flag) == 0 &&
        memcmp(done.magic, "DONE", 4) == 0) {
      uint64_t t_end = mono_ns();
      uint64_t acked = be64toh(done.acked_bytes);
      uint64_t chunks = be64toh(done.chunks_completed);
      uint32_t qp_errs = ntohl(done.qp_errors);
      /* Verify real RDMA DMA payload landed in server MR whenever bytes > 0. */
      if (acked > 0 && memcmp(mr_buf, "RDMW", 4) != 0) {
        fprintf(stderr, "flow %u: RDMA MR canary missing despite %" PRIu64 " B\n",
                flow_id, acked);
        acked = 0;
      }
      uint64_t elapsed_ns = (t_end > t_start) ? (t_end - t_start) : 1ULL;
      double secs = (double)elapsed_ns / 1e9;
      struct srv_flow_result res = {
          .flow_id = flow_id,
          .received_bytes = acked,
          .chunks_received = chunks,
          .elapsed_ms = elapsed_ns / 1000000ULL,
          .goodput_bps = secs > 0.0 ? ((double)acked * 8.0) / secs : 0.0,
          .qp_errors = qp_errs,
      };
      srv_record_result(sh, &res);
    }
  }

  for (uint32_t q = 0; q < qps; q++) {
    if (qp_objs[q]) {
      ibv_destroy_qp(qp_objs[q]);
    }
  }
  ibv_destroy_cq(cq);
  ibv_dereg_mr(mr);
  free(mr_buf);
  close(fd);
  return NULL;
}

static int cmp_srv_flow(const void *a, const void *b) {
  const struct srv_flow_result *fa = (const struct srv_flow_result *)a;
  const struct srv_flow_result *fb = (const struct srv_flow_result *)b;
  return (fa->flow_id > fb->flow_id) - (fa->flow_id < fb->flow_id);
}

static int run_roce_server(const char *bind_spec, const char *stop_file,
                           const char *output_path) {
  struct sockaddr_in sin;
  if (parse_ipv4_port(bind_spec, &sin) < 0) {
    fprintf(stderr, "invalid server bind spec: %s\n", bind_spec);
    return 1;
  }
  char bind_ip[INET_ADDRSTRLEN];
  inet_ntop(AF_INET, &sin.sin_addr, bind_ip, sizeof(bind_ip));

  struct roce_dev_info dev;
  if (open_rocev2_device(bind_ip, &dev) < 0) {
    return 1;
  }

  int lfd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0);
  if (lfd < 0) {
    perror("socket");
    close_rocev2_device(&dev);
    return 1;
  }
  int one = 1;
  setsockopt(lfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  if (bind(lfd, (struct sockaddr *)&sin, sizeof(sin)) < 0) {
    perror("bind");
    close(lfd);
    close_rocev2_device(&dev);
    return 1;
  }
  if (listen(lfd, 1024) < 0) {
    perror("listen");
    close(lfd);
    close_rocev2_device(&dev);
    return 1;
  }

  struct srv_shared shared = {
      .dev = &dev,
      .stop_flag = 0,
      .mu = PTHREAD_MUTEX_INITIALIZER,
      .results = NULL,
      .results_len = 0,
      .results_cap = 0,
  };

  pthread_t *threads = NULL;
  size_t threads_len = 0, threads_cap = 0;
  uint64_t stop_seen_ns = 0;

  for (;;) {
    struct pollfd pfd = {.fd = lfd, .events = POLLIN};
    int prc = poll(&pfd, 1, 20);
    if (prc > 0 && (pfd.revents & POLLIN)) {
      for (;;) {
        int cfd = accept(lfd, NULL, NULL);
        if (cfd < 0) {
          break;
        }
        struct srv_conn_arg *arg = calloc(1, sizeof(*arg));
        if (!arg) {
          close(cfd);
          continue;
        }
        arg->shared = &shared;
        arg->fd = cfd;
        if (threads_len == threads_cap) {
          size_t ncap = threads_cap ? threads_cap * 2 : 32;
          pthread_t *nt = realloc(threads, ncap * sizeof(*threads));
          if (!nt) {
            free(arg);
            close(cfd);
            continue;
          }
          threads = nt;
          threads_cap = ncap;
        }
        if (pthread_create(&threads[threads_len], NULL, srv_conn_worker, arg) ==
            0) {
          threads_len++;
        } else {
          free(arg);
          close(cfd);
        }
      }
    }
    if (file_exists(stop_file)) {
      uint64_t now = mono_ns();
      if (stop_seen_ns == 0) {
        stop_seen_ns = now;
      } else if (now - stop_seen_ns >= 200000000ULL) {
        __atomic_store_n(&shared.stop_flag, 1, __ATOMIC_RELAXED);
        break;
      }
    }
  }

  for (size_t i = 0; i < threads_len; i++) {
    pthread_join(threads[i], NULL);
  }
  free(threads);
  close(lfd);

  if (shared.results_len > 1) {
    qsort(shared.results, shared.results_len, sizeof(shared.results[0]),
          cmp_srv_flow);
  }

  uint64_t total_rx = 0;
  double total_bps = 0.0;
  json_t *flows_arr = json_array();
  for (size_t i = 0; i < shared.results_len; i++) {
    const struct srv_flow_result *r = &shared.results[i];
    total_rx += r->received_bytes;
    total_bps += r->goodput_bps;
    json_t *fo = json_object();
    json_object_set_new(fo, "flow_id", json_integer((json_int_t)r->flow_id));
    json_object_set_new(fo, "received_bytes",
                        json_integer((json_int_t)r->received_bytes));
    json_object_set_new(fo, "chunks_received",
                        json_integer((json_int_t)r->chunks_received));
    json_object_set_new(fo, "elapsed_ms",
                        json_integer((json_int_t)r->elapsed_ms));
    json_object_set_new(fo, "goodput_bps", json_real(r->goodput_bps));
    json_array_append_new(flows_arr, fo);
  }

  json_t *root = json_object();
  json_object_set_new(root, "received_bytes",
                      json_integer((json_int_t)total_rx));
  json_object_set_new(root, "goodput_bps", json_real(total_bps));
  json_object_set_new(root, "flows", flows_arr);

  int rc = json_dump_file(root, output_path, JSON_SORT_KEYS | JSON_COMPACT);
  json_decref(root);
  free(shared.results);
  close_rocev2_device(&dev);
  return rc == 0 ? 0 : 1;
}

/* ---------------- Client implementation ---------------- */

struct step_sync {
  pthread_mutex_t mu;
  pthread_cond_t cv;
  uint32_t total;
  uint32_t arrived;
  uint64_t gen;
  bool aborted;
};

static void step_sync_init(struct step_sync *s, uint32_t total) {
  pthread_mutex_init(&s->mu, NULL);
  pthread_cond_init(&s->cv, NULL);
  s->total = total;
  s->arrived = 0;
  s->gen = 0;
  s->aborted = false;
}

static void step_sync_destroy(struct step_sync *s) {
  pthread_cond_destroy(&s->cv);
  pthread_mutex_destroy(&s->mu);
}

static void step_sync_abort(struct step_sync *s) {
  if (!s || s->total <= 1) {
    return;
  }
  pthread_mutex_lock(&s->mu);
  if (!s->aborted) {
    s->aborted = true;
    pthread_cond_broadcast(&s->cv);
  }
  pthread_mutex_unlock(&s->mu);
}

static bool step_sync_wait(struct step_sync *s) {
  if (!s || s->total <= 1) {
    return true;
  }
  pthread_mutex_lock(&s->mu);
  if (s->aborted) {
    pthread_mutex_unlock(&s->mu);
    return false;
  }
  uint64_t my_gen = s->gen;
  s->arrived++;
  if (s->arrived >= s->total) {
    s->arrived = 0;
    s->gen++;
    pthread_cond_broadcast(&s->cv);
    pthread_mutex_unlock(&s->mu);
    return true;
  }
  while (s->gen == my_gen && !s->aborted) {
    pthread_cond_wait(&s->cv, &s->mu);
  }
  bool ok = !s->aborted;
  pthread_mutex_unlock(&s->mu);
  return ok;
}

struct cli_flow_spec {
  uint32_t flow_id;
  char dst[64];
  uint32_t dst_host;
  size_t chunk_bytes;
  uint64_t think_us;
  char mode[16]; /* "bulk", "rpc", "fixed", "alltoall" */
  uint64_t rounds;
  uint64_t start_delay_ms;
  uint64_t active_ms;
  char role[32];
  bool has_role;
};

struct cli_flow_report {
  uint32_t flow_id;
  uint32_t dst_host;
  char role[32];
  bool has_role;
  uint64_t sent_bytes;
  uint64_t acked_bytes;
  uint64_t chunks_sent;
  uint64_t elapsed_ms;
  double sent_bps;
  uint64_t chunk_p50_us;
  uint64_t chunk_p95_us;
  uint64_t chunk_p99_us;
  uint32_t qp_errors;
  uint64_t *samples_us;
  size_t samples_len;
  uint64_t interval_bytes[MAX_INTERVAL_SEC];
  size_t interval_len;
};

struct cli_worker_ctx {
  struct roce_dev_info *dev;
  char bind_ip[INET_ADDRSTRLEN];
  uint32_t qps_per_flow;
  uint32_t window_wqes;
  bool ecn;
  uint64_t duration_ms;
  volatile uint64_t *shared_start_ns;
  pthread_barrier_t *ready_barrier;
  pthread_barrier_t *go_barrier;
  struct step_sync *step_sync;
  struct cli_flow_spec spec;
  struct cli_flow_report report;
  int err;
};

static int drain_cq_events(struct ibv_comp_channel *ch, struct ibv_cq *cq,
                           int timeout_ms, unsigned int *unacked_events) {
  if (ibv_req_notify_cq(cq, 0) != 0) {
    return -1;
  }
  struct pollfd pfd = {.fd = ch->fd, .events = POLLIN};
  int prc = poll(&pfd, 1, timeout_ms);
  if (prc > 0 && (pfd.revents & POLLIN)) {
    struct ibv_cq *ev_cq = NULL;
    void *ev_ctx = NULL;
    while (ibv_get_cq_event(ch, &ev_cq, &ev_ctx) == 0) {
      (*unacked_events)++;
      if (*unacked_events >= 64) {
        ibv_ack_cq_events(cq, *unacked_events);
        *unacked_events = 0;
      }
    }
    ibv_req_notify_cq(cq, 0);
  }
  return prc;
}

static void *cli_flow_worker(void *raw_arg) {
  struct cli_worker_ctx *w = (struct cli_worker_ctx *)raw_arg;
  const struct cli_flow_spec *spec = &w->spec;
  struct cli_flow_report *rep = &w->report;
  memset(rep, 0, sizeof(*rep));
  rep->flow_id = spec->flow_id;
  rep->dst_host = spec->dst_host;
  rep->has_role = spec->has_role;
  if (spec->has_role) {
    snprintf(rep->role, sizeof(rep->role), "%s", spec->role);
  }

  struct sockaddr_in dst_sin;
  if (parse_ipv4_port(spec->dst, &dst_sin) < 0) {
    fprintf(stderr, "invalid flow dst: %s\n", spec->dst);
    w->err = 1;
    pthread_barrier_wait(w->ready_barrier);
    pthread_barrier_wait(w->go_barrier);
    return NULL;
  }

  int fd = socket(AF_INET, SOCK_STREAM, 0);
  if (fd < 0) {
    perror("client socket");
    w->err = 1;
    pthread_barrier_wait(w->ready_barrier);
    pthread_barrier_wait(w->go_barrier);
    return NULL;
  }

  struct sockaddr_in src_sin;
  memset(&src_sin, 0, sizeof(src_sin));
  src_sin.sin_family = AF_INET;
  inet_pton(AF_INET, w->bind_ip, &src_sin.sin_addr);
  (void)bind(fd, (struct sockaddr *)&src_sin, sizeof(src_sin));

  int one = 1;
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  if (connect(fd, (struct sockaddr *)&dst_sin, sizeof(dst_sin)) < 0) {
    perror("client connect");
    close(fd);
    w->err = 1;
    pthread_barrier_wait(w->ready_barrier);
    pthread_barrier_wait(w->go_barrier);
    return NULL;
  }

  size_t chunk_bytes = spec->chunk_bytes ? spec->chunk_bytes : 16384;
  size_t mr_bytes = chunk_bytes < 65536 ? 65536 : chunk_bytes;
  void *mr_buf = NULL;
  if (posix_memalign(&mr_buf, 4096, mr_bytes) != 0 || !mr_buf) {
    close(fd);
    w->err = 1;
    pthread_barrier_wait(w->ready_barrier);
    pthread_barrier_wait(w->go_barrier);
    return NULL;
  }
  memset(mr_buf, 0x5a, mr_bytes);
  memcpy(mr_buf, "RDMW", 4);
  uint32_t fid_be = htonl(spec->flow_id);
  memcpy((uint8_t *)mr_buf + 4, &fid_be, 4);

  struct ibv_mr *mr = ibv_reg_mr(w->dev->pd, mr_buf, mr_bytes,
                                 IBV_ACCESS_LOCAL_WRITE);
  struct ibv_comp_channel *ch = ibv_create_comp_channel(w->dev->ctx);
  struct ibv_cq *cq =
      ch ? ibv_create_cq(w->dev->ctx, CQ_DEPTH, NULL, ch, 0) : NULL;
  if (!mr || !ch || !cq) {
    if (cq) ibv_destroy_cq(cq);
    if (ch) ibv_destroy_comp_channel(ch);
    if (mr) ibv_dereg_mr(mr);
    free(mr_buf);
    close(fd);
    w->err = 1;
    pthread_barrier_wait(w->ready_barrier);
    pthread_barrier_wait(w->go_barrier);
    return NULL;
  }

  int ch_flags = fcntl(ch->fd, F_GETFL, 0);
  if (ch_flags >= 0) {
    fcntl(ch->fd, F_SETFL, ch_flags | O_NONBLOCK);
  }
  ibv_req_notify_cq(cq, 0);

  uint32_t qps = w->qps_per_flow;
  struct ibv_qp *qp_objs[MAX_QPS_PER_FLOW] = {0};
  struct roce_qp_wire cli_qps[MAX_QPS_PER_FLOW];
  struct roce_qp_wire srv_qps[MAX_QPS_PER_FLOW];
  uint32_t cli_psns[MAX_QPS_PER_FLOW];

  for (uint32_t q = 0; q < qps; q++) {
    struct ibv_qp_init_attr qia;
    memset(&qia, 0, sizeof(qia));
    qia.send_cq = cq;
    qia.recv_cq = cq;
    qia.qp_type = IBV_QPT_RC;
    qia.cap.max_send_wr = MAX_WINDOW_WQES + 8;
    qia.cap.max_recv_wr = 8;
    qia.cap.max_send_sge = 1;
    qia.cap.max_recv_sge = 1;
    qp_objs[q] = ibv_create_qp(w->dev->pd, &qia);
    if (!qp_objs[q]) {
      w->err = 1;
      break;
    }
    cli_psns[q] = ((spec->flow_id * 131u + q * 29u + 0x100u) & 0x00ffffffu);
    /* Symmetric 20-bit flow_label gives each QP a distinct deterministic UDP sport. */
    uint32_t fl =
        (((spec->flow_id * 997u + q * 193u + 1u) & 0x0003fffu) | 0x00010000u);
    memset(&cli_qps[q], 0, sizeof(cli_qps[q]));
    memcpy(cli_qps[q].gid, w->dev->gid.raw, 16);
    cli_qps[q].qpn = htonl(qp_objs[q]->qp_num);
    cli_qps[q].psn = htonl(cli_psns[q]);
    cli_qps[q].flow_label = htonl(fl);
  }

  struct roce_hello hello = {
      .magic = {'S', 'P', 'R', 'C'},
      .flow_id = htonl(spec->flow_id),
      .qps_per_flow = htonl(qps),
      .mr_bytes = htonl((uint32_t)mr_bytes),
      .ecn = htonl(w->ecn ? 1u : 0u),
  };

  if (!w->err &&
      (write_all_fd(fd, &hello, sizeof(hello)) < 0 ||
       write_all_fd(fd, cli_qps, qps * sizeof(cli_qps[0])) < 0 ||
       read_exact_stoppable(fd, srv_qps, qps * sizeof(srv_qps[0]), NULL) < 0)) {
    w->err = 1;
  }

  for (uint32_t q = 0; !w->err && q < qps; q++) {
    if (connect_rc_qp(qp_objs[q], w->dev, cli_psns[q], &srv_qps[q], w->ecn) !=
        0) {
      w->err = 1;
      break;
    }
  }

  /* Synchronize with main thread: all QPs are RTS before start_barrier wait! */
  pthread_barrier_wait(w->ready_barrier);
  pthread_barrier_wait(w->go_barrier);

  unsigned int unacked_cq_events = 0;
  if (!w->err) {
    uint64_t global_start_ns = *w->shared_start_ns;
    uint64_t global_deadline_ns =
        global_start_ns + w->duration_ms * 1000000ULL;

    if (spec->start_delay_ms > 0) {
      uint64_t wake_ns = global_start_ns + spec->start_delay_ms * 1000000ULL;
      uint64_t now = mono_ns();
      if (wake_ns > global_deadline_ns) {
        wake_ns = global_deadline_ns;
      }
      if (wake_ns > now) {
        sleep_ns(wake_ns - now);
      }
    }

    uint64_t flow_start_ns = mono_ns();
    uint64_t flow_deadline_ns = global_deadline_ns;
    if (spec->active_ms > 0) {
      uint64_t cand = flow_start_ns + spec->active_ms * 1000000ULL;
      if (cand < flow_deadline_ns) {
        flow_deadline_ns = cand;
      }
    }

    bool is_rpc = strcmp(spec->mode, "rpc") == 0;
    bool is_fixed = strcmp(spec->mode, "fixed") == 0;
    bool is_alltoall = strcmp(spec->mode, "alltoall") == 0;
    uint64_t target_rounds =
        (is_fixed || is_alltoall) ? (spec->rounds ? spec->rounds : 1) : 0;

    uint64_t remote_vaddr = be64toh(srv_qps[0].vaddr);
    uint32_t remote_rkey = ntohl(srv_qps[0].rkey);

    size_t samples_cap = 256;
    uint64_t *samples = calloc(samples_cap, sizeof(uint64_t));

    if (is_rpc || is_fixed || is_alltoall) {
      /* Synchronous RDMA WRITE chunk/step mode (RPC mice FCT, Ring-AllReduce,
       * or per-round synchronized MoE All-to-All dispatch/combine). Splits each
       * chunk across the `qps` QPs simultaneously and measures exact
       * hardware/transport ACK-confirmed completion latency!
       */
      uint64_t rounds_done = 0;
      while (mono_ns() < flow_deadline_ns &&
             (!(is_fixed || is_alltoall) || rounds_done < target_rounds)) {
        uint64_t t0 = mono_ns();
        uint32_t active_qps = (chunk_bytes >= qps * 1024u) ? qps : 1u;
        size_t base_slice = chunk_bytes / active_qps;
        size_t rem_slice = chunk_bytes % active_qps;
        uint32_t posted = 0;

        for (uint32_t q = 0; q < active_qps; q++) {
          size_t len = base_slice + (q + 1 == active_qps ? rem_slice : 0);
          size_t off = q * base_slice;
          struct ibv_sge sge = {
              .addr = (uint64_t)(uintptr_t)((uint8_t *)mr_buf + off),
              .length = (uint32_t)len,
              .lkey = mr->lkey,
          };
          struct ibv_send_wr wr;
          memset(&wr, 0, sizeof(wr));
          wr.wr_id = q;
          wr.sg_list = &sge;
          wr.num_sge = 1;
          wr.opcode = IBV_WR_RDMA_WRITE;
          wr.send_flags = IBV_SEND_SIGNALED;
          wr.wr.rdma.remote_addr = remote_vaddr + off;
          wr.wr.rdma.rkey = remote_rkey;
          struct ibv_send_wr *bad_wr = NULL;
          if (ibv_post_send(qp_objs[q], &wr, &bad_wr) != 0) {
            rep->qp_errors++;
            break;
          }
          posted++;
          rep->sent_bytes += len;
        }

        uint32_t done_cnt = 0;
        bool step_ok = (posted == active_qps);
        while (done_cnt < posted) {
          struct ibv_wc wcs[MAX_QPS_PER_FLOW];
          int n = ibv_poll_cq(cq, MAX_QPS_PER_FLOW, wcs);
          if (n > 0) {
            for (int i = 0; i < n; i++) {
              done_cnt++;
              if (wcs[i].status != IBV_WC_SUCCESS) {
                rep->qp_errors++;
                step_ok = false;
              }
            }
          } else if (n == 0) {
            if (mono_ns() >= flow_deadline_ns + 2000000000ULL) {
              rep->qp_errors++;
              step_ok = false;
              break;
            }
            drain_cq_events(ch, cq, 5, &unacked_cq_events);
          } else {
            rep->qp_errors++;
            step_ok = false;
            break;
          }
        }

        if (!step_ok) {
          if (is_alltoall) {
            step_sync_abort(w->step_sync);
          }
          break;
        }

        rep->acked_bytes += chunk_bytes;
        rep->chunks_sent++;
        rounds_done++;
        uint64_t t_ack = mono_ns();
        size_t sec_idx = (size_t)((t_ack - global_start_ns) / 1000000000ULL);
        if (sec_idx < MAX_INTERVAL_SEC) {
          rep->interval_bytes[sec_idx] += chunk_bytes;
          if (sec_idx + 1 > rep->interval_len) {
            rep->interval_len = sec_idx + 1;
          }
        }

        if (is_alltoall && !step_sync_wait(w->step_sync)) {
          break;
        }

        uint64_t t1 = is_alltoall ? mono_ns() : t_ack;
        uint64_t lat_us = (t1 > t0) ? ((t1 - t0) / 1000ULL) : 1ULL;
        if (samples) {
          if (rep->samples_len == samples_cap) {
            size_t ncap = samples_cap * 2;
            uint64_t *ns = realloc(samples, ncap * sizeof(*samples));
            if (ns) {
              samples = ns;
              samples_cap = ncap;
            }
          }
          if (rep->samples_len < samples_cap) {
            samples[rep->samples_len++] = lat_us;
          }
        }

        if (spec->think_us > 0 && mono_ns() < flow_deadline_ns) {
          uint64_t wake = mono_ns() + spec->think_us * 1000ULL;
          if (wake >= flow_deadline_ns) {
            break;
          }
          sleep_ns(spec->think_us * 1000ULL);
        }
      }
      if (is_alltoall && rounds_done < target_rounds) {
        step_sync_abort(w->step_sync);
      }
    } else {
      /* Asynchronous windowed multi-QP bulk RDMA WRITE streaming. */
      uint32_t win = w->window_wqes;
      if (win == 0) {
        win = (qps == 1) ? 2u : 1u;
      }
      if (win > MAX_WINDOW_WQES) {
        win = MAX_WINDOW_WQES;
      }

      uint32_t inflight[MAX_QPS_PER_FLOW] = {0};
      uint32_t total_inflight = 0;
      uint64_t post_ts[MAX_QPS_PER_FLOW][MAX_WINDOW_WQES] = {{0}};
      uint32_t next_slot[MAX_QPS_PER_FLOW] = {0};

      for (;;) {
        uint64_t now = mono_ns();
        bool can_send = (now < flow_deadline_ns) && (rep->qp_errors == 0);

        if (can_send) {
          for (uint32_t q = 0; q < qps; q++) {
            while (inflight[q] < win) {
              uint32_t slot = next_slot[q] % win;
              next_slot[q]++;
              post_ts[q][slot] = mono_ns();

              struct ibv_sge sge = {
                  .addr = (uint64_t)(uintptr_t)mr_buf,
                  .length = (uint32_t)chunk_bytes,
                  .lkey = mr->lkey,
              };
              struct ibv_send_wr wr;
              memset(&wr, 0, sizeof(wr));
              wr.wr_id = ((uint64_t)q << 16) | slot;
              wr.sg_list = &sge;
              wr.num_sge = 1;
              wr.opcode = IBV_WR_RDMA_WRITE;
              wr.send_flags = IBV_SEND_SIGNALED;
              wr.wr.rdma.remote_addr = remote_vaddr;
              wr.wr.rdma.rkey = remote_rkey;
              struct ibv_send_wr *bad_wr = NULL;
              if (ibv_post_send(qp_objs[q], &wr, &bad_wr) != 0) {
                rep->qp_errors++;
                can_send = false;
                break;
              }
              inflight[q]++;
              total_inflight++;
              rep->sent_bytes += chunk_bytes;
            }
          }
        }

        if (!can_send && total_inflight == 0) {
          break;
        }

        struct ibv_wc wcs[32];
        int n = ibv_poll_cq(cq, 32, wcs);
        if (n > 0) {
          uint64_t cnow = mono_ns();
          for (int i = 0; i < n; i++) {
            uint32_t q = (uint32_t)(wcs[i].wr_id >> 16);
            uint32_t slot = (uint32_t)(wcs[i].wr_id & 0xffffu);
            if (q < qps && inflight[q] > 0) {
              inflight[q]--;
            }
            if (total_inflight > 0) {
              total_inflight--;
            }
            if (wcs[i].status == IBV_WC_SUCCESS) {
              rep->acked_bytes += chunk_bytes;
              rep->chunks_sent++;
              size_t sec_idx =
                  (size_t)((cnow - global_start_ns) / 1000000000ULL);
              if (sec_idx < MAX_INTERVAL_SEC) {
                rep->interval_bytes[sec_idx] += chunk_bytes;
                if (sec_idx + 1 > rep->interval_len) {
                  rep->interval_len = sec_idx + 1;
                }
              }
              if (samples && q < qps && slot < MAX_WINDOW_WQES &&
                  cnow > post_ts[q][slot] && rep->samples_len < 4096) {
                if (rep->samples_len == samples_cap) {
                  size_t ncap = samples_cap * 2;
                  uint64_t *ns = realloc(samples, ncap * sizeof(*samples));
                  if (ns) {
                    samples = ns;
                    samples_cap = ncap;
                  }
                }
                if (rep->samples_len < samples_cap) {
                  samples[rep->samples_len++] =
                      (cnow - post_ts[q][slot]) / 1000ULL;
                }
              }
            } else {
              rep->qp_errors++;
            }
          }
        } else if (n == 0) {
          if (!can_send && mono_ns() >= flow_deadline_ns + 500000000ULL) {
            break;
          }
          drain_cq_events(ch, cq, 5, &unacked_cq_events);
        } else {
          rep->qp_errors++;
          break;
        }
      }
    }

    uint64_t flow_end_ns = mono_ns();
    uint64_t elapsed_ns =
        (flow_end_ns > flow_start_ns) ? (flow_end_ns - flow_start_ns) : 1ULL;
    rep->elapsed_ms = elapsed_ns / 1000000ULL;
    double secs = (double)elapsed_ns / 1e9;
    rep->sent_bps =
        secs > 0.0 ? ((double)rep->acked_bytes * 8.0) / secs : 0.0;

    if (samples && rep->samples_len > 0) {
      if (is_rpc || is_fixed || is_alltoall) {
        /* Preserve chronological copy for sample_latencies_us, sort a copy for percentiles. */
        uint64_t *sorted = malloc(rep->samples_len * sizeof(uint64_t));
        if (sorted) {
          memcpy(sorted, samples, rep->samples_len * sizeof(uint64_t));
          qsort(sorted, rep->samples_len, sizeof(uint64_t), cmp_u64);
          rep->chunk_p50_us = percentile_u64(sorted, rep->samples_len, 50);
          rep->chunk_p95_us = percentile_u64(sorted, rep->samples_len, 95);
          rep->chunk_p99_us = percentile_u64(sorted, rep->samples_len, 99);
          free(sorted);
        }
        rep->samples_us = samples;
      } else {
        qsort(samples, rep->samples_len, sizeof(uint64_t), cmp_u64);
        rep->chunk_p50_us = percentile_u64(samples, rep->samples_len, 50);
        rep->chunk_p95_us = percentile_u64(samples, rep->samples_len, 95);
        rep->chunk_p99_us = percentile_u64(samples, rep->samples_len, 99);
        free(samples);
        rep->samples_len = 0;
      }
    } else {
      free(samples);
    }

    struct roce_done done = {
        .magic = {'D', 'O', 'N', 'E'},
        .qp_errors = htonl(rep->qp_errors),
        .acked_bytes = htobe64(rep->acked_bytes),
        .chunks_completed = htobe64(rep->chunks_sent),
    };
    (void)write_all_fd(fd, &done, sizeof(done));
  }

  if (unacked_cq_events > 0) {
    ibv_ack_cq_events(cq, unacked_cq_events);
  }
  for (uint32_t q = 0; q < qps; q++) {
    if (qp_objs[q]) {
      ibv_destroy_qp(qp_objs[q]);
    }
  }
  ibv_destroy_cq(cq);
  ibv_destroy_comp_channel(ch);
  ibv_dereg_mr(mr);
  free(mr_buf);
  close(fd);
  return NULL;
}

static int wait_start_barrier(const char *barrier_path) {
  if (!barrier_path || barrier_path[0] == '\0') {
    return 0;
  }
  uint64_t deadline = mono_ns() + 60ULL * 1000000000ULL;
  while (!file_exists(barrier_path)) {
    if (mono_ns() > deadline) {
      fprintf(stderr, "start barrier timed out: %s\n", barrier_path);
      return -1;
    }
    sleep_ns(2000000ULL);
  }
  return 0;
}

static int cmp_cli_worker(const void *a, const void *b) {
  const struct cli_worker_ctx *wa = (const struct cli_worker_ctx *)a;
  const struct cli_worker_ctx *wb = (const struct cli_worker_ctx *)b;
  return (wa->report.flow_id > wb->report.flow_id) -
         (wa->report.flow_id < wb->report.flow_id);
}

static int run_roce_client(const char *job_path, const char *output_path) {
  json_error_t jerr;
  json_t *job = json_load_file(job_path, 0, &jerr);
  if (!job) {
    fprintf(stderr, "failed to parse %s: %s (line %d)\n", job_path, jerr.text,
            jerr.line);
    return 1;
  }

  json_t *j_bind = json_object_get(job, "bind_ip");
  json_t *j_barrier = json_object_get(job, "start_barrier");
  json_t *j_dur = json_object_get(job, "duration_ms");
  json_t *j_qps = json_object_get(job, "qps_per_flow");
  json_t *j_win = json_object_get(job, "window_wqes");
  json_t *j_ecn = json_object_get(job, "ecn");
  json_t *j_flows = json_object_get(job, "flows");

  if (!json_is_string(j_bind) || !json_is_integer(j_dur) ||
      !json_is_array(j_flows)) {
    fprintf(stderr, "invalid job schema in %s\n", job_path);
    json_decref(job);
    return 1;
  }

  const char *bind_ip = json_string_value(j_bind);
  const char *barrier_path =
      json_is_string(j_barrier) ? json_string_value(j_barrier) : NULL;
  uint64_t duration_ms = (uint64_t)json_integer_value(j_dur);
  uint32_t qps_per_flow =
      json_is_integer(j_qps) ? (uint32_t)json_integer_value(j_qps) : 1u;
  uint32_t window_wqes =
      json_is_integer(j_win) ? (uint32_t)json_integer_value(j_win) : 0u;
  bool ecn = json_is_true(j_ecn);
  if (qps_per_flow == 0 || qps_per_flow > MAX_QPS_PER_FLOW) {
    fprintf(stderr, "invalid qps_per_flow: %u\n", qps_per_flow);
    json_decref(job);
    return 1;
  }

  size_t nflows = json_array_size(j_flows);
  if (nflows == 0) {
    if (wait_start_barrier(barrier_path) < 0) {
      json_decref(job);
      return 1;
    }
    json_t *out = json_object();
    json_object_set_new(out, "elapsed_ms", json_integer(0));
    json_object_set_new(out, "flows", json_array());
    int rc = json_dump_file(out, output_path, JSON_SORT_KEYS | JSON_COMPACT);
    json_decref(out);
    json_decref(job);
    return rc == 0 ? 0 : 1;
  }

  struct roce_dev_info dev;
  if (open_rocev2_device(bind_ip, &dev) < 0) {
    json_decref(job);
    return 1;
  }

  uint32_t n_alltoall = 0;
  for (size_t i = 0; i < nflows; i++) {
    json_t *jf_mode = json_object_get(json_array_get(j_flows, i), "mode");
    if (json_is_string(jf_mode) &&
        strcmp(json_string_value(jf_mode), "alltoall") == 0) {
      n_alltoall++;
    }
  }

  struct step_sync step_sync;
  step_sync_init(&step_sync, n_alltoall);

  pthread_barrier_t ready_barrier;
  pthread_barrier_t go_barrier;
  pthread_barrier_init(&ready_barrier, NULL, (unsigned int)(nflows + 1));
  pthread_barrier_init(&go_barrier, NULL, (unsigned int)(nflows + 1));
  volatile uint64_t shared_start_ns = 0;

  struct cli_worker_ctx *workers = calloc(nflows, sizeof(*workers));
  pthread_t *tids = calloc(nflows, sizeof(*tids));
  if (!workers || !tids) {
    free(workers);
    free(tids);
    step_sync_destroy(&step_sync);
    close_rocev2_device(&dev);
    json_decref(job);
    return 1;
  }

  for (size_t i = 0; i < nflows; i++) {
    json_t *f = json_array_get(j_flows, i);
    json_t *jf_id = json_object_get(f, "flow_id");
    json_t *jf_dst = json_object_get(f, "dst");
    json_t *jf_dhost = json_object_get(f, "dst_host");
    json_t *jf_chunk = json_object_get(f, "chunk_bytes");
    json_t *jf_think = json_object_get(f, "think_us");
    json_t *jf_mode = json_object_get(f, "mode");
    json_t *jf_rounds = json_object_get(f, "rounds");
    json_t *jf_sdelay = json_object_get(f, "start_delay_ms");
    json_t *jf_active = json_object_get(f, "active_ms");
    json_t *jf_role = json_object_get(f, "role");

    workers[i].dev = &dev;
    snprintf(workers[i].bind_ip, sizeof(workers[i].bind_ip), "%s", bind_ip);
    workers[i].qps_per_flow = qps_per_flow;
    workers[i].window_wqes = window_wqes;
    workers[i].ecn = ecn;
    workers[i].duration_ms = duration_ms;
    workers[i].shared_start_ns = &shared_start_ns;
    workers[i].ready_barrier = &ready_barrier;
    workers[i].go_barrier = &go_barrier;
    workers[i].step_sync = &step_sync;

    workers[i].spec.flow_id =
        json_is_integer(jf_id) ? (uint32_t)json_integer_value(jf_id) : (uint32_t)i;
    snprintf(workers[i].spec.dst, sizeof(workers[i].spec.dst), "%s",
             json_is_string(jf_dst) ? json_string_value(jf_dst) : "");
    workers[i].spec.dst_host =
        json_is_integer(jf_dhost) ? (uint32_t)json_integer_value(jf_dhost) : 0u;
    workers[i].spec.chunk_bytes =
        json_is_integer(jf_chunk) ? (size_t)json_integer_value(jf_chunk) : 16384u;
    workers[i].spec.think_us =
        json_is_integer(jf_think) ? (uint64_t)json_integer_value(jf_think) : 0ULL;
    snprintf(workers[i].spec.mode, sizeof(workers[i].spec.mode), "%s",
             json_is_string(jf_mode) ? json_string_value(jf_mode) : "bulk");
    workers[i].spec.rounds =
        json_is_integer(jf_rounds) ? (uint64_t)json_integer_value(jf_rounds) : 0ULL;
    workers[i].spec.start_delay_ms =
        json_is_integer(jf_sdelay) ? (uint64_t)json_integer_value(jf_sdelay) : 0ULL;
    workers[i].spec.active_ms =
        json_is_integer(jf_active) ? (uint64_t)json_integer_value(jf_active) : 0ULL;
    if (json_is_string(jf_role)) {
      workers[i].spec.has_role = true;
      snprintf(workers[i].spec.role, sizeof(workers[i].spec.role), "%s",
               json_string_value(jf_role));
    }

    if (pthread_create(&tids[i], NULL, cli_flow_worker, &workers[i]) != 0) {
      fprintf(stderr, "pthread_create failed\n");
      return 1;
    }
  }

  /* Wait until all QPs are connected and in RTS before waiting on start_barrier! */
  pthread_barrier_wait(&ready_barrier);
  int barrier_rc = wait_start_barrier(barrier_path);
  for (size_t i = 0; i < nflows; i++) {
    if (workers[i].err || barrier_rc < 0) {
      step_sync_abort(&step_sync);
      break;
    }
  }
  shared_start_ns = mono_ns();
  pthread_barrier_wait(&go_barrier);

  int any_err = (barrier_rc < 0) ? 1 : 0;
  for (size_t i = 0; i < nflows; i++) {
    pthread_join(tids[i], NULL);
    if (workers[i].err) {
      any_err = 1;
    }
  }

  uint64_t total_elapsed_ms = (mono_ns() - shared_start_ns) / 1000000ULL;
  step_sync_destroy(&step_sync);
  pthread_barrier_destroy(&ready_barrier);
  pthread_barrier_destroy(&go_barrier);

  if (nflows > 1) {
    qsort(workers, nflows, sizeof(workers[0]), cmp_cli_worker);
  }

  json_t *flows_arr = json_array();
  for (size_t i = 0; i < nflows; i++) {
    const struct cli_flow_report *r = &workers[i].report;
    json_t *fo = json_object();
    json_object_set_new(fo, "flow_id", json_integer((json_int_t)r->flow_id));
    json_object_set_new(fo, "dst_host", json_integer((json_int_t)r->dst_host));
    if (r->has_role) {
      json_object_set_new(fo, "role", json_string(r->role));
    }
    /* Report ACK-confirmed RDMA WRITE bytes as sent_bytes for wall-clock goodput. */
    json_object_set_new(fo, "sent_bytes",
                        json_integer((json_int_t)r->acked_bytes));
    json_object_set_new(fo, "posted_bytes",
                        json_integer((json_int_t)r->sent_bytes));
    json_object_set_new(fo, "chunks_sent",
                        json_integer((json_int_t)r->chunks_sent));
    json_object_set_new(fo, "elapsed_ms",
                        json_integer((json_int_t)r->elapsed_ms));
    json_object_set_new(fo, "sent_bps", json_real(r->sent_bps));
    json_object_set_new(fo, "chunk_p50_us",
                        json_integer((json_int_t)r->chunk_p50_us));
    json_object_set_new(fo, "chunk_p95_us",
                        json_integer((json_int_t)r->chunk_p95_us));
    json_object_set_new(fo, "chunk_p99_us",
                        json_integer((json_int_t)r->chunk_p99_us));
    json_object_set_new(fo, "qp_errors",
                        json_integer((json_int_t)r->qp_errors));
    json_object_set_new(fo, "tcp_info", json_null());

    if (r->samples_us && r->samples_len > 0) {
      json_t *sa = json_array();
      for (size_t s = 0; s < r->samples_len; s++) {
        json_array_append_new(sa, json_integer((json_int_t)r->samples_us[s]));
      }
      json_object_set_new(fo, "sample_latencies_us", sa);
    }
    free(r->samples_us);

    if (r->interval_len > 0) {
      json_t *ia = json_array();
      for (size_t s = 0; s < r->interval_len; s++) {
        json_array_append_new(ia,
                              json_integer((json_int_t)r->interval_bytes[s]));
      }
      json_object_set_new(fo, "interval_bytes", ia);
    }

    json_array_append_new(flows_arr, fo);
  }

  json_t *out = json_object();
  json_object_set_new(out, "elapsed_ms",
                      json_integer((json_int_t)total_elapsed_ms));
  json_object_set_new(out, "flows", flows_arr);
  int dump_rc =
      json_dump_file(out, output_path, JSON_SORT_KEYS | JSON_COMPACT);

  json_decref(out);
  free(workers);
  free(tids);
  close_rocev2_device(&dev);
  json_decref(job);
  return (any_err == 0 && dump_rc == 0) ? 0 : 1;
}

int main(int argc, char **argv) {
  if (argc == 5 && strcmp(argv[1], "roce-server") == 0) {
    return run_roce_server(argv[2], argv[3], argv[4]);
  }
  if (argc == 4 && strcmp(argv[1], "roce-client") == 0) {
    return run_roce_client(argv[2], argv[3]);
  }
  fprintf(stderr,
          "usage:\n"
          "  %s roce-server <bind_ip:port> <stop_file> <output.json>\n"
          "  %s roce-client <job.json> <output.json>\n",
          argv[0], argv[0]);
  return 2;
}
