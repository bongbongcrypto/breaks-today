# Breaks Today: gate run

Checks whether the official Bittensor Python SDK can read each target subnet's metagraph.

- `targets.json` lists the testnet subnets flagged by a read-only storage scan (registered neurons whose stored axon has `ip_type` 4 and an `ip` above 2^32-1) and unflagged controls on testnet and mainnet.
- `probe.py run` calls `client.subnets.metagraph(netuid, block=B)` for each target and records `ok`, `red` (the SDK raised) or `grey` (timeout, connection, endpoint or node error, retried once, never counted as red). A raw `read("metagraph")` at the same block B counts the out-of-range IPv4 axons that the typed read saw.
- `probe.py cli` runs two `btcli` forms on a few targets as a diagnostic.
- `.github/workflows/gate.yml` installs `bittensor==11.3.8` on a GitHub-hosted runner, runs both, uploads the JSONL files and writes a table to the job summary.

Everything is read-only: no wallet, no keys, no extrinsics. Endpoints are the public `test` and `finney` entry points.
