/* SPDX-License-Identifier: MIT */
#include <assert.h>
#include "vpp-isis-validate.h"

int main (void)
{
  const unsigned types[] = {17, 20, 25, 27};
  const unsigned headers[] = {20, 27, 33, 17};
  for (unsigned i = 0; i < 4; ++i)
    {
      uint8_t p[64] = {0x83, headers[i], 1, 6, types[i], 1};
      unsigned offset = types[i] == 17 ? 17 : 8;
      p[offset + 1] = headers[i];
      assert (spraypoint_isis_valid (p, headers[i]));
      assert (spraypoint_isis_valid (p, sizeof p)); /* Ethernet padding */
      for (unsigned n = 0; n < headers[i]; ++n)
        assert (!spraypoint_isis_valid (p, n));
      p[offset + 1] = headers[i] - 1;
      assert (!spraypoint_isis_valid (p, sizeof p));
      p[offset + 1] = sizeof p + 1;
      assert (!spraypoint_isis_valid (p, sizeof p));
      p[offset + 1] = headers[i];
      p[0] = 0x45; /* Not IS-IS, even on the control TAP. */
      assert (!spraypoint_isis_valid (p, sizeof p));
      p[0] = 0x83; p[4] = 15; /* LAN IIH outside the lab profile. */
      assert (!spraypoint_isis_valid (p, sizeof p));
    }
  return 0;
}
