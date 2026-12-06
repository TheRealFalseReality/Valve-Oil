## Context

The takeover (`take-over-qidi-app-duties`) gave each installed service the reviewed app builds, by file size, with the bytes of Valve Oil's patch, so a service did nothing when the app on disk wasn't patched. The agent also took its Moonraker name (`QD_MAX4`, `QD_PLUS5`, `S5`) from the build entry.

## Decisions

- No service reads the app file. Valve Oil installs only on firmware whose app it patches, and a QIDI firmware update Valve Oil runs installs Valve Oil again, so while Valve Oil is installed the app is patched.
- The agent's name is the SOC file name in `/home/qidi/update/firmware_manifest.json` up to `_SOC_`, the same prefix `installer/package.yaml` lists per printer as `soc_file_prefix`. Without it the agent exits, and systemd starts it again.

## Risks / Trade-offs

- [An app QIDI's own updater installed runs beside Valve Oil's services until Valve Oil installs again] → both may do a duty, such as mounting a drive the app already mounted, which finds it mounted.
