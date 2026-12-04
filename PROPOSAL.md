# Breaks Today

- Event: 2026 Bittensor Global Hackathon, Checkpoint #1 proposal
- Track: Bittensor Developer Tools & Infrastructure
- Team: Bongbong, solo builder (X @bongbongcrypto)

Breaks Today will publish a daily grid showing whether the official Bittensor Python SDK's metagraph read works on each testnet and mainnet subnet, in the latest release and in the older versions that subnet repos pin. Four releases have run on the same 36 subnets so far. On 26 testnet subnets that store an out-of-range axon IP, 11.3.8 and 11.1.0 raise and return no metagraph, while 10.5.0 and 10.3.0 return one. So on the same stored records, a read that returns a metagraph in the two 10.x releases raises in the two 11.x releases. The 10.x result is not clean either: the 84 addresses we recorded from it are not valid IPv4 (section 2). The failure is not new in 11.3.8: 11.1.0 fails too, and the 11.3.8 `metagraph.py` is byte-identical to the 2026-08-18 version [7].

## 1. Problem

One bad on-chain record can break the SDK's metagraph read of a whole subnet, and as of 2026-12-03 UTC we found no public page, on GitHub or in the HackQuest gallery, showing which subnet and version pairs fail. We know of two kinds of record that do this.

- In August an axon IP above 2^32 stopped btcli 11.1.0 from reading all 231 neurons of testnet SN13 [1].
- On SN2, a commitment stored as a plain string broke the metagraph read: issue #3064, filed 2026-08-09 and closed 2026-12-03 [2]. The fix reached main on 2026-08-18, four days after release 11.1.0 [3]. The issue's closing comment says it was fixed in 11.2.0, which PyPI lists only as a release candidate; the first stable release after the fix was 11.3.0 on 2026-10-07 [11].

Old releases stay in use. SN22 pinned 10.3.0 in July [4] and pins 11.1.0 as of 2026-12-04 UTC [12], and the data-universe subnet repo still pins 10.3.0 [13]. The quickstart tells unattended setups to pin an exact version [5].

## 2. Measured so far (2026-12-03 and 2026-12-04 UTC)

A keyless scan of testnet at block 8,581,471 counted 667 netuids and flagged 26 where a registered neuron's axon has `ip_type` 4 and an IP above 2^32-1. GitHub Actions ran bittensor 11.3.8 on those 26 and on 10 unflagged controls, 5 per network, on 2026-12-03. On 2026-12-04 it ran 11.3.8, 11.1.0, 10.5.0 and 10.3.0 on the same 36 subnets at commit c17a06c (five runs, linked below).

- 11.3.8, both runs: all 26 flagged subnets are red with `ipaddress.AddressValueError` from `_axon_endpoint` at `bittensor/metagraph.py:573` [7]. Testnet 13 gave "103784026349467 (>= 2**32) is not permitted as an IPv4 address".
- 11.1.0: all 26 are red, 25 with the same error at `bittensor/metagraph.py:544`. Testnet 118 raises `AttributeError: 'str' object has no attribute 'items'` from `_timelock_round` instead. That is consistent with issue #3064, which quotes the same frame and message [2]; we have not read that subnet's commitments.
- 10.5.0 and 10.3.0: none of the 26 raises; each call returns a metagraph. For 84 of the 94 out-of-range axons (the probe records up to 8 per subnet), the address came back as IPv6-style text with `ip_type` still 4 [16]. Testnet 13 UID 29, stored as 103784026349467, came back as `::5e64:1a06:1f9b`.
- All 10 controls are green in every run. No read timed out, hit an endpoint error or was retried.
- Each cell read the head block B and ran the read at B (testnet 8,581,743 to 8,586,293, mainnet 9,643,253 to 9,647,797, runtime spec 498). A raw read at the same B found the same 94 out-of-range axons among 3,970 neurons on the 26 subnets in all five runs, and none on the controls. The scan had listed 93; it missed UID 13 on netuid 134.

## 3. Proposed solution

- Each cell pairs one netuid (the scan counted 667 on testnet and 133 on mainnet) with one SDK version: 11.3.8, 11.1.0, 10.5.0 (the last 10.x) [11] or a version pinned in a subnet repo, such as 10.3.0 [13].
- Green means the read returned a metagraph, red means it raised, and grey marks a timeout or endpoint error, retried and never counted as red.
- Green does not mean every field is right. In all 102 green cells so far the neuron count equalled the raw read at B, yet the 10.x cells on the 26 flagged subnets return an address that is not valid IPv4. Whether the grid needs a "read works, value wrong" state is an open design point.
- A red cell shows the exception, SDK file and line, the on-chain record when the raw read at B holds the value the error quotes (77 of the 78 red cells so far; the other is testnet 118 on 11.1.0), a repro and a bug report ready to copy.
- First seen, last seen and days red are kept per cell. A chain-side fix shows as red turning green; an SDK fix shows as a green cell in the new version's column.
- Users need no wallet, key or TAO to open the page or fetch results.json.

## 4. Technical architecture

The full pipeline will run from one public repo. Like the five runs so far, it will use a GitHub-hosted runner.

1. `watch` checks hourly for a new runtime spec or bittensor release, which starts a full run; otherwise there is one run a day.
2. `targets` lists netuids from `SubtensorModule.NetworksAdded` and SDK pins from the GitHub repos that subnets list in their on-chain identity (`SubnetIdentitiesV3`).
3. `probe` runs one job per SDK version and network. Each job checks the release wheel's sha256 against the PyPI digest, installs it and saves the dependency list pip resolved that day. The four releases so far all ran on Python 3.12. For each netuid the job reads the head block B, runs the read at B with a timeout, then makes a raw read at B that does no address formatting, and writes one JSON line per cell.
4. `merge` writes results.json and history.json to a data branch, and `pages` shows them on a static GitHub Pages site.

## 5. Bittensor integration plan

- In 11.x the read under test is `client.subnets.metagraph(netuid, block=B)`, which calls `SubnetInfoRuntimeApi.get_metagraph` and reads the Commitments maps [7]; the raw read is `read("metagraph")` at B. In 10.x the read is `Subtensor.metagraph(netuid, block=B)` [8][15] and the raw read is the decoded result of `NeuronInfoRuntimeApi.get_neurons_lite` at B. On a red cell the raw read names the UID and stored value.
- The probe has one read path for 11.x and one for 10.x. 10.5.0 and 10.3.0 build the address with `str(netaddr.IPAddress(data["ip"]))`, with no IPv4 range check on that line [16]; both runs resolved netaddr 1.3.0.
- In 11.3.8, `btcli subnets metagraph N --json` has its own copy of `_axon_endpoint` and failed on testnet 13 and 104. On the same subnets `btcli query metagraph --netuid N --json`, which returns the raw metagraph record, stayed green.
- Probes pin wss://test.finney.opentensor.ai:443 and wss://entrypoint-finney.opentensor.ai:443, turn off the mainnet fallback and archive pools, and space cells 2 seconds apart. B is a fresh head, so no archive node was needed.
- The 94 records did not change across the five runs, which span about 15 hours: the same 94 (netuid, UID and IP), all with port 0, appear in each. We have not established when or how they were stored. The August report describes this failure on testnet SN13 but gives no IP value [1].
- The tool only reads chain state. Testnet comes first: a mainnet scan at block 9,642,981 found no such IP in 5,343 axon records.

## 6. Initial roadmap

- Done, 2026-12-03 UTC: first run, 11.3.8 on 36 cells (26 red, 10 green).
- Done, 2026-12-04 UTC: 10.x read path in the probe; 11.3.8, 11.1.0, 10.5.0 and 10.3.0 on the same 36 cells (each 11.x run 26 red and 10 green, each 10.x run 36 green).
- 12-05 to 12-13: daily 11.3.8 runs over every listed netuid (about 800); results.json schema v1; grid page v1; a decision on the "read works, value wrong" state.
- 12-14 to 12-22 (Checkpoint #2 closes 2026-12-22 23:59 UTC+8): all versions and repo pins on every netuid, red-cell repro, a reusable GitHub Action that tests a subnet's pinned SDK on its own netuid, README, first demo video.
- 01-04 to 01-12: history view, bug reports, schema docs, final video and pitch (due 2027-01-12 23:59 UTC+8).

## 7. What is new

The documented official checks are Python unit tests on a fake substrate and localnet-recorded fixtures, regression tests and a Python metadata drift gate against a mainnet clone [6][9], and Rust, TypeScript, try-runtime, localnet SDK end-to-end and indexer-shape tests [10]. A scheduled smoke suite runs every 6 hours on devnet, testnet and mainnet and checks that blocks are finalizing [14]. None of these, as documented, builds each live subnet's metagraph with the released Python packages or tests old pins. The nearest outside product we found is metagraphed [17], a registry and block explorer that probes each subnet's published endpoints on a 15-minute cycle. Its README says nothing about testing Bittensor SDK versions. On 2026-12-04 UTC we found no issue or PR in the subtensor repo for the out-of-range axon IP failure (searched for the error text, `_axon_endpoint` and `IPv4Address`), though it was reported on X in August [1].

## Sources (checked 2026-12-04 UTC)

1. https://x.com/nimsaraonline/status/2093357182356271378
2. https://github.com/RaoFoundation/subtensor/issues/3064
3. https://github.com/RaoFoundation/subtensor/commit/90190e7592e9f6bf0cde13f5014d6ad8971f69ca (the fix is `_field_items` in sdk/python/bittensor/metagraph.py)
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
15. https://github.com/RaoFoundation/bittensor/blob/b9af04ad3452dde398460d464598837313226101/bittensor/core/subtensor.py#L4748 (v10.5.0; the same method is at line 4393 in v10.3.0)
16. https://github.com/RaoFoundation/bittensor/blob/b9af04ad3452dde398460d464598837313226101/bittensor/core/chain_data/axon_info.py#L86 (v10.5.0; same file in 10.3.0)
17. https://metagraph.sh and https://github.com/JSONbored/metagraphed

## Our measurements

- First run, 11.3.8 on 2026-12-03, with its job summary: https://github.com/bongbongcrypto/breaks-today/actions/runs/47176341187
- 11.3.8 on 2026-12-04: https://github.com/bongbongcrypto/breaks-today/actions/runs/47308479670
- 10.5.0 on 2026-12-04: https://github.com/bongbongcrypto/breaks-today/actions/runs/47308988765
- 10.3.0 on 2026-12-04: https://github.com/bongbongcrypto/breaks-today/actions/runs/47309510238
- 11.1.0 on 2026-12-04: https://github.com/bongbongcrypto/breaks-today/actions/runs/47309979175
- Scan: keyless JSON-RPC on https://test.finney.opentensor.ai:443 (block 8,581,471) and https://entrypoint-finney.opentensor.ai:443 (block 9,642,981). On 2026-12-03 UTC that endpoint had already pruned block 9,642,981; https://archive.chain.opentensor.ai:443 served it.
