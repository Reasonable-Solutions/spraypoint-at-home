/* SPDX-License-Identifier: MIT */
#include <stddef.h>
#include <stdint.h>

/* A complete, contiguous P2P / L2 PDU. Ethernet padding is allowed; truncated
 * PDUs and chained buffers are not forwarded by this deliberately small hook. */
static inline int
spraypoint_isis_valid (const uint8_t *p, size_t length)
{
  if (length < 8 || p[0] != 0x83 || p[2] != 1 ||
      (p[3] != 0 && p[3] != 6) || p[5] != 1 || (p[4] & 0xe0))
    return 0;
  uint8_t type = p[4];
  uint8_t header = type == 17 ? 20 : type == 20 ? 27 :
                   type == 25 ? 33 : type == 27 ? 17 : 0;
  if (!header || p[1] != header || length < header)
    return 0;
  size_t offset = type == 17 ? 17 : 8;
  size_t declared = ((size_t) p[offset] << 8) | p[offset + 1];
  return declared >= header && declared <= length;
}
