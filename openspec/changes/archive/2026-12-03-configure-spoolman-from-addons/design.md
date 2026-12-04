## Context

Valve Oil already maps spools to slots. Moonraker owns the transport to Spoolman, reads `[spoolman]` at startup, and reports connection state through its API.

## Goals / Non-Goals

- Configure and verify the external URL through the existing Add-ons service and UI, preserving the current spool mappings.
- Do not install Spoolman, change Klipper or board firmware, or introduce a new client or dependency.

## Decisions

- Reuse the Add-ons service as the write boundary. Use Moonraker's `/server/config` to locate the owning file, preserve unrelated contents with a targeted atomic edit, and apply through `/server/restart`. Do not implement a separate config store.
- Validate the printer's HTTP(S) route with a read-only request to `<base>/api/v1/info`. Preserve any base path for Moonraker. For HTTPS use normal certificate and hostname verification, with no redirects or downgrade. A proxy must also support WebSocket upgrades to `<base>/api/v1/spool`.
- Use `/server/spoolman/status`, not the HTTP probe, as the source of the connected indicator. A successful save and a live Spoolman connection are separate outcomes.
- Use the installer lock, compare the previously saved URL and current file contents, and recheck printer state immediately before writing. Do not retry a refused save automatically.

## Risks / Trade-offs

- An HTTP check can pass while a reverse proxy rejects WebSocket upgrades. Keep the saved address visible and report it as disconnected until Moonraker reports success.
- A restart request can close before acknowledging. Wait for effective config read-back before deciding whether to restore the file, and do not overwrite concurrent edits during restoration. Moonraker restarts inside its own process, so the only sign it restarted is that it stops answering. Restore the file only when Moonraker refused the restart or answered with the previous address for the whole wait. Once it has stopped answering, it may already have read the new file, so keep it.
- A name lookup isn't covered by socket timeouts and can take 5 s per nameserver. Limit it on its own, probe before taking the locks that keep prints from starting, and keep the whole save under the page's wait.
- A valid URL can point at a different inventory. Keep spool IDs intact and tell operators to check their assignments when switching inventories.

## Migration Plan

Existing `[spoolman]` settings remain valid; no migration is needed. The manual Moonraker setup remains available as a fallback.
