# Breaks Today

Breaks Today will publish a daily grid showing whether the official Bittensor Python SDK's metagraph read works on each testnet and mainnet subnet, in the latest release and in the older versions subnets pin. The plan is in [PROPOSAL.md](PROPOSAL.md) (2026 Bittensor Global Hackathon, Checkpoint #1).

## Status

This repo holds the first gate run only. Run 47176341187 (2026-12-03 UTC) put bittensor 11.3.8 on 36 subnets: all 26 flagged testnet subnets were red with `ipaddress.AddressValueError`, and all 10 controls were green. Job summary: https://github.com/bongbongcrypto/breaks-today/actions/runs/47176341187

## Files

- `targets.json` lists the testnet subnets flagged by a read-only storage scan (registered neurons whose stored axon has `ip_type` 4 and an `ip` above 2^32-1) and unflagged controls on testnet and mainnet.
- `probe.py run` calls `client.subnets.metagraph(netuid, block=B)` for each target and records `ok`, `red` (the SDK raised), `absent` (no such subnet) or `grey` (a timeout, connection, endpoint or node error, retried once, or the run's time budget used up). Grey is never counted as red. A raw `read("metagraph")` at the same block B counts the out-of-range IPv4 axons that the typed read saw.
- `probe.py cli` runs two `btcli` forms on a few targets as a diagnostic.
- `.github/workflows/gate.yml` installs `bittensor==11.3.8` on a GitHub-hosted runner, runs both, keeps `results.jsonl`, `env.json`, `pip-freeze.txt` and `cli.jsonl` as run artifacts for 30 days and writes a table to the job summary.

Everything is read-only: no wallet, no keys, no extrinsics. Endpoints are the public `test` and `finney` entry points.
