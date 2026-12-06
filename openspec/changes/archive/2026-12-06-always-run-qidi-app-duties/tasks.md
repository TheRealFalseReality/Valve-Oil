## 1. Services

- [x] 1.1 Remove the app-build check and its data line from `vo_qidi_agent.py`, `vo_usb_mount.py`, and `vo_box_monitor.py`, and stop the installer filling it in; verify with `installer/tests/host/test_qidi_agent.py`, `test_box_config.py`, and `test_system_optimization_flow.py`.
- [x] 1.2 Name the agent from QIDI's firmware manifest; verify with a test for each printer's SOC file name, checked against the manifests on a Max 4, a Plus 5, and a Smart 5.
- [x] 1.3 Update `docs/install.md` and `docs/under-the-hood.md`; verify with `python3 scripts/check_changed.py`.

## 2. Hardware

- [x] 2.1 Install on a printer and confirm `vo-qidi-agent` registers under the printer's name and the Box monitor and USB mounter run.

## Workflow follow-up

- Archive this change after release.
