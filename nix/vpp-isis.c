/* SPDX-License-Identifier: MIT
 * Opt-in, link-local IS-IS transport only. Never imports Linux routes, punts IP,
 * resolves neighbors, or makes any SprayPoint forwarding decision.
 */
#include <vlib/vlib.h>
#include <vnet/vnet.h>
#include <vnet/plugin/plugin.h>
#include <vnet/ethernet/ethernet.h>
#include <vnet/llc/llc.h>
#include <vpp/app/version.h>
#include "vpp-isis-validate.h"

static u32 *peers;
static u8 *physical;
typedef enum { UNPAIRED, MALFORMED, TO_HOST, TO_FABRIC, N_ERRORS } isis_error_t;
static char *errors[] = { "unpaired IS-IS interface", "invalid IS-IS frame",
                         "IS-IS frames to Holo", "IS-IS frames to fabric" };

VLIB_NODE_FN (spraypoint_isis_node) (vlib_main_t *vm, vlib_node_runtime_t *node,
                                  vlib_frame_t *frame)
{
  u32 *from = vlib_frame_vector_args (frame);
  for (u32 i = 0; i < frame->n_vectors; i++)
    {
      u32 bi = from[i], next = 0;
      vlib_buffer_t *b = vlib_get_buffer (vm, bi);
      u32 rx = vnet_buffer (b)->sw_if_index[VLIB_RX];
      isis_error_t error = UNPAIRED;
      if (rx < vec_len (peers) && peers[rx] != ~0)
        {
          u8 *p = vlib_buffer_get_current (b);
          u8 *ethernet = (u8 *) ethernet_buffer_get_header (b);
          word rewind = p - ethernet;
          error = MALFORMED;
          /* llc-input has already consumed the LLC header. Validate the
           * original SAP/control bytes and a complete standard common header.
           * Only the four P2P/Level-2 PDUs used by this lab are transported. */
          if (!(b->flags & VLIB_BUFFER_NEXT_PRESENT) &&
              rewind >= 17 && rewind <= 64 &&
              p[-3] == 0xfe && p[-2] == 0xfe && p[-1] == 3 &&
              spraypoint_isis_valid (p, b->current_length))
            {
              vnet_buffer (b)->sw_if_index[VLIB_TX] = peers[rx];
              vlib_buffer_advance (b, -rewind);
              next = 1;
              error = physical[rx] ? TO_HOST : TO_FABRIC;
            }
        }
      if (next == 0) b->error = node->errors[error];
      else vlib_node_increment_counter (vm, node->node_index, error, 1);
      vlib_set_next_frame_buffer (vm, node, next, bi);
    }
  return frame->n_vectors;
}
VLIB_REGISTER_NODE (spraypoint_isis_node) = {
  .name = "spraypoint-isis", .vector_size = sizeof (u32),
  .type = VLIB_NODE_TYPE_INTERNAL, .n_errors = N_ERRORS, .error_strings = errors,
  .n_next_nodes = 2, .next_nodes = { [0] = "error-drop", [1] = "interface-output" },
};

static clib_error_t *pair_command (vlib_main_t *vm, unformat_input_t *input,
                                 vlib_cli_command_t *cmd)
{
  vnet_main_t *vnm = vnet_get_main ();
  u32 phy = ~0, host = ~0;
  if (!unformat (input, "%U %U", unformat_vnet_sw_interface, vnm, &phy,
                 unformat_vnet_sw_interface, vnm, &host) ||
      unformat_check_input (input) != UNFORMAT_END_OF_INPUT || phy == host)
    return clib_error_return (0, "expected distinct physical and TAP interfaces");
  if ((phy < vec_len (peers) && peers[phy] != ~0) ||
      (host < vec_len (peers) && peers[host] != ~0))
    return clib_error_return (0, "interface already paired");
  vlib_worker_thread_barrier_sync (vm);
  vec_validate_init_empty (peers, clib_max (phy, host), ~0);
  vec_validate (physical, clib_max (phy, host));
  peers[phy] = host; peers[host] = phy; physical[phy] = 1; physical[host] = 0;
  vlib_worker_thread_barrier_release (vm);
  return 0;
}
VLIB_CLI_COMMAND (spraypoint_isis_pair_command, static) = {
  .path = "spraypoint isis pair",
  .short_help = "spraypoint isis pair <physical> <tap>", .function = pair_command,
};
static clib_error_t *interface_add_del (vnet_main_t *vnm, u32 index, u32 is_add)
{
  /* Never retain a pair through deletion and sw_if_index reuse. */
  if (!is_add && index < vec_len (peers) && peers[index] != ~0)
    {
      peers[peers[index]] = ~0;
      peers[index] = ~0;
    }
  return 0;
}
VNET_SW_INTERFACE_ADD_DEL_FUNCTION (interface_add_del);
static clib_error_t *isis_init (vlib_main_t *vm)
{
  llc_protocol_info_t *info = llc_get_protocol_info (&llc_main, LLC_PROTOCOL_osi_layer5);
  if (info && info->node_index != ~0)
    return clib_error_return (0, "LLC IS-IS handler already registered");
  llc_register_input_protocol (vm, LLC_PROTOCOL_osi_layer5, spraypoint_isis_node.index);
  return 0;
}
VLIB_INIT_FUNCTION (isis_init) = { .runs_after = VLIB_INITS ("llc_init") };
VLIB_PLUGIN_REGISTER () = { .version = VPP_BUILD_VER,
                           .description = "SprayPoint lab IS-IS control-frame transport" };
