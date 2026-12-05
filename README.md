# Breaks Today

Breaks Today will publish a daily grid showing whether the official Bittensor Python SDK's metagraph read works on each testnet and mainnet subnet, in the latest release and in the older versions that subnet repos pin. The plan is in [PROPOSAL.md](PROPOSAL.md) (2026 Bittensor Global Hackathon, Checkpoint #1).

## Status

Four releases have run on the same 36 subnets: 26 testnet subnets flagged by a storage scan and 10 unflagged controls (5 testnet, 5 mainnet). No cell was grey or absent in any run.

| bittensor | run (UTC date) | 26 flagged | 10 controls |
|---|---|---|---|
| 11.3.8 | [47176341187](https://github.com/bongbongcrypto/breaks-today/actions/runs/47176341187) (2026-12-03) | 26 red | 10 ok |
| 11.3.8 | [47308479670](https://github.com/bongbongcrypto/breaks-today/actions/runs/47308479670) (2026-12-04) | 26 red | 10 ok |
| 11.1.0 | [47309979175](https://github.com/bongbongcrypto/breaks-today/actions/runs/47309979175) (2026-12-04) | 26 red | 10 ok |
| 10.5.0 | [47308988765](https://github.com/bongbongcrypto/breaks-today/actions/runs/47308988765) (2026-12-04) | 26 ok | 10 ok |
| 10.3.0 | [47309510238](https://github.com/bongbongcrypto/breaks-today/actions/runs/47309510238) (2026-12-04) | 26 ok | 10 ok |

- 11.3.8 raises `ipaddress.AddressValueError` from `bittensor/metagraph.py:573` (`_axon_endpoint`) on all 26 flagged subnets.
- 11.1.0 raises the same error from `bittensor/metagraph.py:544` on 25 of them. On testnet subnet 118 it raises `AttributeError: 'str' object has no attribute 'items'` from `bittensor/metagraph.py:500` (`_timelock_round`).
- 10.5.0 and 10.3.0 do not raise. `Subtensor.metagraph` returns all 26 metagraphs. The probe recorded the returned address for 84 of the 94 out-of-range axons (up to 8 per subnet), and all 84 came back as IPv6-style text with `ip_type` still 4. On testnet subnet 13, UID 29, the stored `ip` 103784026349467 becomes `::5e64:1a06:1f9b`.
- In all five runs (2026-12-03 and 2026-12-04 UTC) the raw read at block B found the same chain data: 94 out-of-range IPv4 axons across the 26 flagged subnets (3,970 neurons) and none on the controls.
- The four 2026-12-04 runs used commit c17a06c, Python 3.12.16 and runtime spec 498. Each release's wheel matched its PyPI sha256; its dependencies were resolved by pip on the day of the run and are listed in that run's `pip-freeze.txt`.

## Files

- `targets.json` lists the testnet subnets flagged by a read-only storage scan (registered neurons whose stored axon has `ip_type` 4 and an `ip` above 2^32-1) and unflagged controls on testnet and mainnet.
- `probe.py run` reads each target's metagraph at one block B with the installed release and records `ok`, `red` (the SDK raised), `absent` (no such subnet) or `grey` (a timeout, connection, endpoint or node error, retried once, or the run's time budget used up). Grey is never counted as red.
  - 11.x: `client.subnets.metagraph(netuid, block=B)`; the raw read is `read("metagraph")` at B.
  - 10.x: `Subtensor.metagraph(netuid, block=B)`; the raw read is the decoded result of `NeuronInfoRuntimeApi.get_neurons_lite` at B. For an `ok` cell it also records the address the SDK returned for up to 8 out-of-range axons.
  - The raw read counts the out-of-range IPv4 axons that the typed read saw at B.
- `probe.py cli` runs two `btcli` forms on a few targets as a diagnostic (11.x only; the 10.x wheel has no `btcli`).
- `probe.py summary` writes the job summary: the gate verdict for 11.3.8, plain counts for any other release.
- `.github/workflows/gate.yml` runs on manual dispatch with one input, `sdk_version` (11.3.8, 11.1.0, 10.5.0 or 10.3.0). On a GitHub-hosted runner with Python 3.12 it downloads that wheel, checks its sha256, installs it and runs the steps above. `results.jsonl`, `env.json`, `pip-freeze.txt`, `wheel-sha256.txt` and `cli.jsonl` are kept as run artifacts for 90 days (30 days for run 47176341187). Copies of the artifacts of the five runs above are in `results/`, one folder per run, so they can be read without a GitHub sign-in. In the two 10.x copies the `block_hash` field is left out (the block number is kept); the original artifacts have it.
- `compare.py RUNS_DIR` reads downloaded artifacts and prints, per release, the status counts, red signatures, block range and the cells that differ from the 11.3.8 run. Standard library only.

Everything is read-only: no wallet, no keys, no extrinsics. Endpoints are the public `test` and `finney` entry points.
