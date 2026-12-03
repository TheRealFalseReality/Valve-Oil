## 1. Configure Moonraker safely

- [x] 1.1 Wire Spoolman setup to the existing Add-ons service and verify the host tests cover first setup, preserving included config, stale saves and busy refusal.
- [x] 1.2 Verify a certificate-valid HTTPS save against isolated Moonraker and Spoolman instances, including a reverse-proxy prefix, and reject untrusted or mismatched certificates before writing.

## 2. Add the operator flow

- [x] 2.1 Expose setup in Valve Oil's Add-ons settings, document HTTP(S) addresses and the manual fallback, and confirm the UI shows connection state, retains a rejected draft and blocks saves during printing against fake Moonraker.

## 3. Check and package

- [x] 3.1 Run strict OpenSpec validation and the project identifier, installer, UI and installer version checks; update package metadata and changelog for the bundle change.

## Workflow follow-up

- Sync or archive the change when the project adopts the behavior; leave the delta separate during PR review.
