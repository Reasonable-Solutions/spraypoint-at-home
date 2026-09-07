/* SPDX-License-Identifier: MIT */
#pragma once
#include <stdint.h>
/* Deliberately independent of VPP's generated ABI. IPv4 integers are host order. */
typedef struct { uint32_t index, table, address, kind, flags, weight; } sp_path;
typedef struct {
  uint32_t id, address, length, n_paths;
  char name[64];
  uint8_t mac[6], source, padding;
  sp_path paths[255];
} sp_row;
void *sp_open(const char *path, int *error);
void sp_close(void *client);
int sp_call(void *client, unsigned operation, const sp_row *input, unsigned add);
unsigned sp_count(void *client);
int sp_get(void *client, unsigned index, sp_row *output);
