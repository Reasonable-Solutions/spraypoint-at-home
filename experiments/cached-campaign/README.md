# Guarded adoption of cached selection

This composes the existing verified flat-CPU executor with the standalone
cached selector. Neither the frozen campaign scripts nor either previously
validated executor's source files are modified.

## Adoption gates

1. The full accelerated selector must finish and report `reference_equal: true`.
   A missing reference is a waiting state: `finalize.py` can recover the saved
   candidate using complete journal coverage and recorded source identities,
   then compare it later without rerunning selection. Recovery is explicitly
   labeled in the report; unavailable timings are not invented.
2. Its selection bytes must match the original campaign's saved selection.
3. Its source, environment, plan and result identities must still agree. The
   existing flat-CPU activation and original freeze checks must also pass.
4. Only then may the currently armed campaign invocation be stopped and resumed
   under the same unit name, with flat CPU and cached selection together.
5. A new cached-selection receipt from the replacement process must confirm
   exact equality before the handoff reports `activated`.

Completed checkpoints are retained. A partially running batch may be recomputed,
as with previous pauses. Resume uses the original `all` pipeline and twelve
workers, CPUQuota=1200%, nice 10; cached selection uses two workers within that
budget. It recomputes selection through verified cached summaries, rather than
blindly returning the saved winner. All candidate values and the input digest
must still match the reference.

## Automatic handoff

`handoff.py arm` creates a transient systemd timer which checks readiness every
30 seconds, without a busy-wait process. The timer is bound to the original
campaign invocation and the full-check invocation. If the user stops/replaces
the campaign, it cancels and **does not restart it**. Failed equivalence or changed
sources block adoption while leaving the original job untouched. A failed
replacement launch is reported, not retried indefinitely.

The local pending handoff uses:

- Timer: `spraypoint-cached-handoff-v1.timer`
- One-shot check: `spraypoint-cached-handoff-v1.service`
- Durable status: `target/cached-handoff-v3/terminal.json` (absent while pending)
- Campaign unit remains: `spraypoint-regime-v1.service`
- Activation: `target/regime-v1/executors/cached-selection-v1/activation.json`
- Per-pass verification: `target/regime-v1/executors/cached-selection-v1/runs/`

```sh
# Inspect the pending handoff and current job.
systemctl --user status spraypoint-cached-handoff-v1.timer
journalctl --user -u spraypoint-cached-handoff-v1.service -n 20 --no-pager
systemctl --user status spraypoint-regime-v1.service

# Cancel automatic handoff without stopping the campaign.
systemctl --user stop spraypoint-cached-handoff-v1.timer

# Pause the campaign too, if CPU is needed elsewhere.
systemctl --user stop spraypoint-regime-v1.service
```

The normal first-time arm command (requires both original and full-check jobs
to be running, and a new output directory) is:

```sh
nix develop -c python experiments/cached-campaign/handoff.py arm target/cached-handoff-v1
```

The timer uses the pinned Nix Python environment and PATH from that command,
including `labelg` required by the original freeze guard. No global
packages or permanent NixOS service configuration are installed.

## Full-dataset verification and recovery, 2026-09-10

The full accelerated run completed 520 graph groups and saved its candidate at
21:09, but its immediate comparison failed because the original result was not
ready. The original completed selection at 21:30. The saved outputs subsequently
matched exactly, including all candidate scores and the discovery-input digest;
see [full-selection-verification.json](full-selection-verification.json).

The first handoff record remains blocked for historical evidence. A second
preflight exposed the timer's missing Nix PATH before stopping the campaign;
that record also remains intact. The third handoff supplies the correct PATH
and launched the composed executor at 21:33. It verifies a live cached pass
before marking adoption complete. Check the current `v3/terminal.json` for that
final status. No graph calculation was rerun to recover the missing report.

Live adoption completed: at 21:36 the first cached pass finished in **171.1 s**
with exact equality and no summary rebuilds. The original pass had taken about
122 minutes, an observed wall-time ratio of roughly 43x for selection, not the
whole campaign. The handoff status is `activated`; its timer disarmed. The
campaign advanced to validation, whose repeat selection check also uses the
cache. See [live-verification.json](live-verification.json).

Eight focused recovery/handoff tests passed, including reference-not-ready,
later exact equality, mismatch diagnostics, and no-stop-on-failed-proof cases.

After activation, a manual resume uses `runner.py all target/regime-v1 --binary
target/regime-v1/bin/spraypoint-experiments --workers 12` inside the pinned Nix
environment. As before, never start two campaign coordinators concurrently.

## Verification

Focused tests cover pending/read-only behavior, user stop/replacement, failed
full proof, stop-before-launch order, and rejection of changed cached results or
inputs. A transient service lifecycle probe confirmed that a stopped transient
unit can be recreated under the same name. Full scientific equivalence remains
the separate selector gate; these handoff tests cannot substitute for it.

```sh
nix develop -c python experiments/cached-campaign/test_handoff.py
nix develop -c ruff check experiments/cached-campaign
```
