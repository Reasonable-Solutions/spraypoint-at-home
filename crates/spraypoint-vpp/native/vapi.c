/* SPDX-License-Identifier: MIT */
#include "vapi.h"
#include <arpa/inet.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <vapi/vapi.h>
#include <vapi/interface.api.vapi.h>
#include <vapi/ip.api.vapi.h>
#include <vapi/fib.api.vapi.h>
DEFINE_VAPI_MSG_IDS_INTERFACE_API_JSON;
DEFINE_VAPI_MSG_IDS_IP_API_JSON;
DEFINE_VAPI_MSG_IDS_FIB_API_JSON;
_Static_assert(sizeof(sp_path) == 24, "Rust/C path layout differs");
_Static_assert(sizeof(sp_row) == 6208, "Rust/C row layout differs");

typedef struct {
  vapi_ctx_t ctx;
  sp_row *rows;
  unsigned count, capacity;
  int done, error, poisoned;
} client;

static sp_row *row(client *c) {
  if (c->count >= 131072) { c->error = -10002; return NULL; }
  if (c->count == c->capacity) {
    unsigned capacity = c->capacity ? c->capacity * 2 : 16;
    void *p = realloc(c->rows, capacity * sizeof(sp_row));
    if (!p) { c->error = -10003; return NULL; }
    c->rows = p; c->capacity = capacity;
  }
  sp_row *r = &c->rows[c->count++]; memset(r, 0, sizeof(*r)); return r;
}
static int reply(client *c, vapi_error_e rv, bool last) {
  if (rv != VAPI_OK) c->error = rv;
  if (c->error && !last) c->poisoned = 1;
  if (last || c->error) c->done = 1;
  return c->error != 0;
}
static uint32_t ip(const void *p) { uint32_t n; memcpy(&n, p, 4); return ntohl(n); }
static void put_ip(void *p, uint32_t n) { n = htonl(n); memcpy(p, &n, 4); }

static vapi_error_e tables(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last,
                          vapi_payload_ip_table_details *p) {
  client *c = u;
  if (!reply(c, rv, last) && p && !p->table.is_ip6) {
    sp_row *r = row(c); if (!r) return VAPI_EUSER;
    r->id = p->table.table_id; memcpy(r->name, p->table.name, 64);
  }
  return VAPI_OK;
}
static vapi_error_e interfaces(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last,
                              vapi_payload_sw_interface_details *p) {
  client *c = u;
  if (!reply(c, rv, last) && p) {
    sp_row *r = row(c); if (!r) return VAPI_EUSER;
    r->id = p->sw_if_index; r->length = p->flags;
    memcpy(r->name, p->interface_name, 64); memcpy(r->mac, p->l2_address, 6);
  }
  return VAPI_OK;
}
static vapi_error_e routes(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last,
                          vapi_payload_ip_route_v2_details *p) {
  client *c = u;
  if (!reply(c, rv, last) && p) {
    sp_row *r = row(c); if (!r) return VAPI_EUSER;
    r->id = p->route.table_id; r->address = ip(p->route.prefix.address.un.ip4);
    r->length = p->route.prefix.len; r->n_paths = p->route.n_paths;
    r->source = p->route.src;
    if (r->n_paths > 255) {
      c->error = -10005;
      if (!last) c->poisoned = 1;
      c->done = 1;
      return VAPI_OK;
    }
    for (unsigned i = 0; i < r->n_paths; ++i) {
      vapi_type_fib_path *h = &p->route.paths[i];
      r->paths[i] = (sp_path){h->sw_if_index, h->table_id, ip(h->nh.address.ip4),
                             h->type, h->flags, h->weight};
      if (h->proto != 0 || h->preference || h->n_labels) c->error = -10004;
    }
  }
  return VAPI_OK;
}
static vapi_error_e addresses(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last,
                             vapi_payload_ip_address_details *p) {
  client *c = u;
  if (!reply(c, rv, last) && p) {
    sp_row *r = row(c); if (!r) return VAPI_EUSER;
    r->id = p->sw_if_index; r->address = ip(p->prefix.address.un.ip4);
    r->length = p->prefix.len;
  }
  return VAPI_OK;
}
static vapi_error_e sources(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last,
                           vapi_payload_fib_source_details *p) {
  client *c = u;
  if (!reply(c, rv, last) && p) {
    sp_row *r = row(c); if (!r) return VAPI_EUSER;
    r->id = p->src.id; memcpy(r->name, p->src.name, 64);
  }
  return VAPI_OK;
}
static vapi_error_e get_table(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last,
                             vapi_payload_sw_interface_get_table_reply *p) {
  client *c = u;
  if (!reply(c, rv, last) && p) {
    if (p->retval) { c->error = p->retval; return VAPI_OK; }
    sp_row *r = row(c); if (!r) return VAPI_EUSER;
    r->id = p->vrf_id;
  }
  return VAPI_OK;
}
static vapi_error_e get_hash(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last,
                            vapi_payload_spraypoint_get_ip4_flow_hash_reply *p) {
  client *c = u;
  if (!reply(c, rv, last) && p) {
    if (p->retval) { c->error = p->retval; return VAPI_OK; }
    sp_row *r = row(c); if (!r) return VAPI_EUSER;
    r->id = p->table_id; r->address = p->flow_hash_config; r->length = p->router_id;
  }
  return VAPI_OK;
}
#define REPLY(name) \
static vapi_error_e cb_##name(vapi_ctx_t ctx, void *u, vapi_error_e rv, bool last, \
                              vapi_payload_##name##_reply *p) { \
  client *c = u; reply(c, rv, last); if (p && p->retval) c->error = p->retval; return VAPI_OK; }
REPLY(ip_table_add_del)
REPLY(ip_route_add_del)
REPLY(sw_interface_set_table)
REPLY(sw_interface_add_del_address)
REPLY(sw_interface_set_flags)
REPLY(set_ip_flow_hash_v2)
REPLY(set_ip_flow_hash_router_id)

void *sp_open(const char *path, int *error) {
  client *c = calloc(1, sizeof(*c));
  if (!c) { *error = -10003; return NULL; }
  *error = vapi_ctx_alloc(&c->ctx);
  if (*error) { free(c); return NULL; }
  *error = vapi_connect_ex(c->ctx, "spraypoint", path, 16, 64,
                          VAPI_MODE_NONBLOCKING, true, true);
  if (*error) { vapi_ctx_free(c->ctx); free(c); return NULL; }
  return c;
}
void sp_close(void *p) {
  client *c = p; if (!c) return;
  vapi_disconnect(c->ctx); vapi_ctx_free(c->ctx); free(c->rows); free(c);
}
unsigned sp_count(void *p) { return ((client *)p)->count; }
int sp_get(void *p, unsigned n, sp_row *out) {
  client *c = p; if (n >= c->count) return -10005;
  memcpy(out, &c->rows[n], sizeof(*out)); return 0;
}

#define SEND(name, alloc_args, body, callback) do { \
  if (!vapi_is_msg_available(c->ctx, vapi_msg_id_##name)) return -10006; \
  vapi_msg_##name *m = vapi_alloc_##name alloc_args; \
  if (!m) return -10003; \
  body; rv = vapi_##name(c->ctx, m, callback, c); \
} while (0)

int sp_call(void *p, unsigned op, const sp_row *r, unsigned add) {
  client *c = p;
  if (!r || r->n_paths > 255) return -10005;
  if (c->poisoned) return -10007;
  c->count = 0; c->done = 0; c->error = 0;
  int rv = 0;
  switch (op) {
  case 0: SEND(ip_table_dump, (c->ctx), {}, tables); break;
  case 1: SEND(sw_interface_dump, (c->ctx, 0), {m->payload.sw_if_index = ~0u;}, interfaces); break;
  case 2: SEND(ip_route_v2_dump, (c->ctx), {m->payload.table.table_id = r->id;}, routes); break;
  case 3: SEND(ip_table_add_del, (c->ctx), {
    m->payload.is_add = add; m->payload.table.table_id = r->id;
    memcpy(m->payload.table.name, r->name, 64);
  }, cb_ip_table_add_del); break;
  case 4: SEND(sw_interface_set_table, (c->ctx), {
    m->payload.sw_if_index = r->id; m->payload.vrf_id = r->address;
  }, cb_sw_interface_set_table); break;
  case 5: SEND(sw_interface_get_table, (c->ctx), {m->payload.sw_if_index = r->id;}, get_table); break;
  case 6: SEND(sw_interface_add_del_address, (c->ctx), {
    m->payload.sw_if_index = r->id; m->payload.is_add = add;
    m->payload.prefix.len = r->length; put_ip(m->payload.prefix.address.un.ip4, r->address);
  }, cb_sw_interface_add_del_address); break;
  case 7: SEND(ip_address_dump, (c->ctx), {m->payload.sw_if_index = r->id;}, addresses); break;
  case 8: SEND(ip_route_add_del, (c->ctx, r->n_paths), {
    m->payload.is_add = add; m->payload.is_multipath = false;
    m->payload.route.table_id = r->id; m->payload.route.prefix.len = r->length;
    put_ip(m->payload.route.prefix.address.un.ip4, r->address);
    m->payload.route.n_paths = r->n_paths;
    for (unsigned i = 0; i < r->n_paths; ++i) {
      const sp_path *h = &r->paths[i]; vapi_type_fib_path *v = &m->payload.route.paths[i];
      v->sw_if_index = h->index; v->table_id = h->table; v->weight = h->weight;
      v->type = h->kind; v->flags = h->flags; put_ip(v->nh.address.ip4, h->address);
    }
  }, cb_ip_route_add_del); break;
  case 9: SEND(sw_interface_set_flags, (c->ctx), {
    m->payload.sw_if_index = r->id; m->payload.flags = add ? 1 : 0;
  }, cb_sw_interface_set_flags); break;
  case 10: SEND(set_ip_flow_hash_v2, (c->ctx), {
    m->payload.table_id = r->id; m->payload.flow_hash_config = r->address;
  }, cb_set_ip_flow_hash_v2); break;
  case 11: SEND(set_ip_flow_hash_router_id, (c->ctx), {
    m->payload.router_id = r->id;
  }, cb_set_ip_flow_hash_router_id); break;
  case 12: SEND(fib_source_dump, (c->ctx), {}, sources); break;
  case 13: SEND(spraypoint_get_ip4_flow_hash, (c->ctx), {
    m->payload.table_id = r->id;
  }, get_hash); break;
  default: return -10008;
  }
  if (rv) { c->poisoned = 1; return rv; }
  struct timespec start, now; clock_gettime(CLOCK_MONOTONIC, &start);
  while (!c->done) {
    rv = vapi_dispatch_one_timedwait(c->ctx, 1);
    if (rv != VAPI_OK && rv != VAPI_EAGAIN) { c->poisoned = 1; return rv; }
    clock_gettime(CLOCK_MONOTONIC, &now);
    if (now.tv_sec - start.tv_sec >= 10) { c->poisoned = 1; return -10009; }
  }
  return c->error;
}
