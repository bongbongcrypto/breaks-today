# Breaks Today

- Event: 2026 Bittensor Global Hackathon, Checkpoint #1 proposal
- Track: Bittensor Developer Tools & Infrastructure
- Team: Bongbong, solo builder (X @bongbongcrypto)

Breaks Today will publish a daily grid showing whether the official Bittensor Python SDK's metagraph read works on each testnet and mainnet subnet, in the latest release and in the older versions subnets pin. Its first run found that the newest release, 11.3.8, cannot build the typed metagraph of 26 testnet subnets: `client.subnets.metagraph` raises on a malformed axon IP. The failing code is not new in 11.3.8; its `metagraph.py` is byte-identical to the 2026-08-18 version [7].

## 1. Problem

One bad on-chain record can break the SDK's metagraph read of a whole subnet, and we found no public page, on GitHub or in the HackQuest gallery, showing which subnet and version pairs fail.

- In August an axon IP above 2^32 stopped btcli 11.1.0 from reading all 231 neurons of testnet SN13 [1].
- On SN2, a commitment stored as a plain string broke the metagraph read: issue #3064, filed 2026-08-09 and closed 2026-12-03 [2]. The fix reached main on 2026-08-18, four days after release 11.1.0 [3]; the first stable release after it was 11.3.0 on 2026-10-07 [11].
- Old releases stay in use. SN22 pinned 10.3.0 in July [4] and pins 11.1.0 today [12], and the data-universe subnet repo still pins 10.3.0 [13]. The quickstart tells unattended setups to pin an exact version [5].

## 2. First run (2026-12-03 UTC)

A keyless scan of all 667 testnet netuids at block 8,581,471 flagged 26 where a registered neuron's axon has `ip_type` 4 and an IP above 2^32-1. GitHub Actions then ran bittensor 11.3.8 on those 26 and on 10 unflagged controls (run 47176341187, linked below).

- All 26 flagged subnets are red with `ipaddress.AddressValueError` from `_axon_endpoint` at `bittensor/metagraph.py:573` [7]. SN13 gave "103784026349467 (>= 2**32) is not permitted as an IPv4 address".
- All 10 controls, 5 per network, are green. No read timed out or hit an endpoint error.
- Each cell first read the head block B (8,581,743 to 8,581,753 on testnet, 9,643,253 to 9,643,255 on mainnet, both on runtime spec 498) and ran the typed read at B.
- A raw `read("metagraph")` at the same B worked on all 26 red cells and found 94 such axons among 3,970 neurons; each error quotes the IP of the first such UID on its subnet. The scan's UID check had dropped one of them, on netuid 134.

## 3. Proposed solution

- Each cell pairs one netuid (667 on testnet, 133 on mainnet) with one SDK version: 11.3.8, 11.1.0, 10.5.0 (the last 10.x) [11] or a version pinned in a subnet repo, such as 10.3.0 [13].
- Green means the metagraph read works, red means it raises, and grey marks a timeout or endpoint error, retried and never counted as red.
- A red cell shows the exception, SDK file and line, the on-chain record when the raw read at B holds the value the error quotes (all 26 first-run reds did), a repro and a bug report ready to copy.
- First seen, last seen and days red are kept per cell. A chain-side fix shows as red turning green; an SDK fix shows as a green cell in the new version's column.
- Users need no wallet, key or TAO to open the page or fetch results.json.

## 4. Technical architecture

The full pipeline will run from one public repo. Like the first run, it will use a GitHub-hosted runner.

1. `watch` checks hourly for a new runtime spec or bittensor release, which starts a full run; otherwise there is one run a day.
2. `targets` lists netuids from `SubtensorModule.NetworksAdded` and SDK pins from the GitHub repos that subnets list in their on-chain identity (`SubnetIdentitiesV3`).
3. `probe` runs one job per SDK version and network, each on its own Python pin. For each netuid it reads the head block B and runs the read at B with a timeout (11.x jobs also make the raw read at B), writing one JSON line per cell.
4. `merge` writes results.json and history.json to a data branch, and `pages` shows them on a static GitHub Pages site.

## 5. Bittensor integration plan

- The read under test in 11.x is `client.subnets.metagraph(netuid, block=B)`, which calls `SubnetInfoRuntimeApi.get_metagraph` and reads the Commitments maps [7]; on a red cell, the raw `read("metagraph")` at B names the UID and stored value. In 10.x it is `Subtensor.metagraph(netuid, block=B)` [8][15].
- `btcli subnets metagraph N --json` has its own copy of `_axon_endpoint` and failed on SN13 and SN104. On the same subnets `btcli query metagraph --netuid N --json`, which returns the raw metagraph record, stayed green.
- Probes pin wss://test.finney.opentensor.ai:443 and wss://entrypoint-finney.opentensor.ai:443, turn off the mainnet fallback and archive pools, and space cells 2 seconds apart. B is a fresh head, so no archive node was needed.
- Only 11.3.8 has run so far; the probe has no 10.x path yet.
- The tool only reads chain state. Testnet comes first: a mainnet scan at block 9,642,981 found no such IP in 5,343 axon records.

## 6. Initial roadmap

- Done, 2026-12-03 UTC: first run, 11.3.8 on 36 cells (26 red, 10 green).
- 12-04 to 12-13: 11.1.0, 10.5.0 and 10.3.0 on the same 36 cells; daily 11.3.8 runs over all 800 netuids; results.json schema v1; grid page v1.
- 12-14 to 12-22 (Checkpoint #2 closes 2026-12-22 23:59 UTC+8): all versions and repo pins on every netuid, red-cell repro, README, first demo video.
- 01-04 to 01-12: history view, bug reports, a reusable GitHub Action that tests a subnet's pinned SDK on its own netuid, schema docs, final video and pitch (due 2027-01-12 23:59 UTC+8).

## 7. What is new

The official checks run Python unit tests on a fake substrate and localnet-recorded fixtures, a Python metadata drift gate against a mainnet clone [6][9], and Rust, TypeScript and try-runtime tests [10]. A scheduled smoke suite runs every 6 hours on devnet, testnet and mainnet and checks that blocks are finalizing [14]. None of these, as documented, builds each live subnet's metagraph with the released Python packages or tests old pins. On 2026-12-03 UTC we found no issue or PR in the subtensor repo for the failure above (searched for the error text, `_axon_endpoint` and `IPv4Address`), though it was reported on X in August [1].

## Sources (checked 2026-12-03 UTC)

1. https://x.com/nimsaraonline/status/2093357182356271378
2. https://github.com/RaoFoundation/subtensor/issues/3064
3. https://github.com/RaoFoundation/subtensor/commit/90190e7592e9f6bf0cde13f5014d6ad8971f69ca
4. https://x.com/taodotcom/status/2078060090209227165
5. https://www.bittensor.com/docs/quickstart
6. https://www.bittensor.com/docs/internals/sdk-tests
7. https://github.com/RaoFoundation/subtensor/blob/90190e7592e9f6bf0cde13f5014d6ad8971f69ca/sdk/python/bittensor/metagraph.py (formatter: lines 563-573; same file in 11.3.8 and main)
8. https://www.bittensor.com/docs/migration
9. https://www.bittensor.com/docs/internals/mainnet-clone
10. https://www.bittensor.com/docs/internals/testing
11. https://pypi.org/project/bittensor/ (release dates)
12. https://github.com/Desearch-ai/subnet-22/blob/dfc0af5a58c5743ab08e305dda5c3c77bf6b6eff/requirements.txt
13. https://github.com/macrocosm-os/data-universe/blob/588031c45e9ba63a5d374950db44f769dd515e2f/requirements.txt
14. https://github.com/RaoFoundation/subtensor/blob/24df82f16984c684f0380344c27c3715995cb1dd/.github/workflows/scheduled-smoke-tests.yml and https://github.com/RaoFoundation/subtensor/blob/24df82f16984c684f0380344c27c3715995cb1dd/ts-tests/suites/smoke/test-block-finalization.ts
15. https://github.com/RaoFoundation/bittensor/blob/b9af04ad3452dde398460d464598837313226101/bittensor/core/subtensor.py#L4748 (v10.5.0; same in 10.3.0)

## Our measurements

- First run, with its job summary: https://github.com/bongbongcrypto/breaks-today/actions/runs/47176341187
- Scan: keyless JSON-RPC on https://test.finney.opentensor.ai:443 (block 8,581,471) and https://entrypoint-finney.opentensor.ai:443 (block 9,642,981). That endpoint has since pruned block 9,642,981; https://archive.chain.opentensor.ai:443 still serves it.
