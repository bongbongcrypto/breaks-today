# Breaks Today

- Event: 2026 Bittensor Global Hackathon, Checkpoint #1 proposal
- Track: Bittensor Developer Tools & Infrastructure
- Team: Bongbong, solo builder (X @bongbongcrypto)

Breaks Today will run the Bittensor Python SDK versions that mainnet subnet repos pin against testnet and mainnet each time a runtime spec version changes or an SDK release appears, and publish which pinned versions fail install, import or a metagraph read, and which subnet repos pin them. Weight setting is not checked. Between those events it keeps a daily grid. A census on 2026-12-05 found 90 active mainnet subnet repos that declare the SDK: 54 capped at 10.x, whose last release was 2026-06-25, 33 on 11.x, 2 at 9.x or lower and 1 unpinned. Mainnet enacted 56 runtime upgrades from 2026-06-01 to 2026-12-04. Built so far: a read probe, one GitHub Actions workflow and five runs of four releases on 36 subnets. The rest is a plan and is marked as planned.

## 1. Problem

A runtime upgrade can stop a released SDK from working. For the break we examined, no official source named the affected versions.

- On 2026-07-16 mainnet went from spec 424 to 432. Repos reported failed metagraph reads and `set_weights` calls on SDK 9.9.0, 9.12.2, 10.1.0 and 10.2.0 [1][2][3][4]. 37 repos (26 named in mainnet subnet identities, 11 others) pushed SDK bump or compatibility commits within six days; 7 PR or issue bodies we read confirm the cause; the other 30 are judged from titles. One validator repo records its last weights at 19:28 UTC and its fix merged at 01:54 UTC the next day [2].
- The v431 announcement of 2026-07-13 listed the `NetUid` metadata type change in one clause without versions, and the v432 release notes did not mention it. Teams named a floor afterwards in their own PRs and disagreed (10.3.0 and 10.5.0) [1][2]. We found 0 issues about this break in the official trackers.
- The archived SDK repo says no further releases will be cut from it [5]; the 54 repos capped at 10.x have no newer 10.x release to move to [6]. 61 of the 90 use an exact pin.

## 2. Measured so far (2026-12-03 to 2026-12-05 UTC)

Testnet lead (archive RPC reads; no SDK was run):

- Mainnet enacted spec 432 at block 8,636,190, 2026-07-16T19:30:12Z. Its metadata carries the `NetUid` path type; block 8,636,189 does not.
- Testnet metadata carries that type from spec 429, block 7,547,934, 2026-07-13T04:31:12Z, and not at spec 428, block 7,545,036. That is 86.98 hours before mainnet. Whether a pinned SDK fails at that testnet block has not been run, and we have not confirmed that this type change is what broke the SDKs (the 424 to 432 jump spans 892 commits).
- The 86.98 hours is one release that waited for mainnet signatures. Over 12 measured pairs where testnet and mainnet ran the same spec (432, 437 and 486 to 498; testnet specs 438 to 485 were not checked, so this is a sample), testnet led by a median of 74.0 minutes (minimum 19.2 minutes, maximum 18.44 hours; 5 of 12 under 60 minutes). The lead exists because the upstream release pipeline deploys testnet before it proposes the mainnet upgrade [7]; if that changes, the lead goes away. Before the pipeline started on 2026-07-12, mainnet received specs 421 and 422 ahead of testnet.

Pin census (on-chain `SubnetIdentitiesV3` plus GitHub API reads): 129 identity records, 115 repos scanned, 103 active (pushed on or after 2026-09-06, not archived), 90 declaring the SDK. Exact pins include 10.5.0 (24 repos), 10.3.0 (7) and 11.1.0 (4). 42 of the 90 are on versions we have not run. The repo named on chain may not be the code a team deploys, ranges were read from the specifier with nothing installed, and in 3 repos (SN1, SN9, SN89) the lockfile and the manifest name different versions.

Probe runs (GitHub Actions; 26 testnet subnets that store an axon IP above 2^32-1 and 10 controls; per-cell output is in the run logs):

- 11.3.8 (2026-12-03, 12-04) and 11.1.0 (12-04): 26 flagged red, 10 controls green. The error is `ipaddress.AddressValueError` from `_axon_endpoint` (`metagraph.py:573` in 11.3.8) [8], except testnet 118 on 11.1.0, which raises `AttributeError`.
- 10.5.0 and 10.3.0 (12-04): all 36 green. The probe recorded the returned address for 84 of the 94 out-of-range axons (up to 8 per subnet), and all 84 came back as IPv6-style text with `ip_type` 4 [9]. A raw read at the same block found the same 94 among 3,970 neurons in all five runs.
- These red cells are testnet. A mainnet scan found 0 such records in 5,343 axons, and the 5 mainnet controls are green.

## 3. Proposed solution

- Event run (planned): on a new spec version on either network, including testnet specs that never reach mainnet (428 to 431, 489 and 496 did not; the `NetUid` type appears from 429), or a new PyPI release, run each pinned version through install, import and the metagraph read. Mainnet reads use the netuids of the repos that pin the version plus fixed controls. Testnet reads use a fixed netuid set, because whether netuids match across the two networks is not checked.
- Notice (planned): one dated record per event with the versions that failed, the failing call and error, the versions that still pass, and the repos from the census that pin a failed version. Output is JSON, a page and a feed. The tool sends no message to anyone.
- GitHub Action (planned): a subnet repo adds it to its own CI to run its pinned SDK on its own netuid, on a schedule and on each event, and the job fails when the read does.
- Pages (planned): the pin census (netuid, repo, pin, bucket) and the daily grid (probe built): green if the read returned a metagraph, red if it raised, grey for timeouts and endpoint errors.

Limits:

- The checks are reads. `set_weights` needs a signing key and is not covered. The cited July 16 reports hit metagraph reads and `set_weights` together.
- Advance warning depends on the replay and, if it holds, applies to held releases, not routine upgrades: routine lead is about an hour (median 74 minutes over 12 pairs).
- No remedy is shipped. The notice for a red pin lists the versions that still pass the read. Whether a tested patch for a metadata break on 10.5.0 is feasible will be decided after the July 16 replay and reported with reasons.
- How many of the 56 upgrades broke a pinned SDK is not measured (spec 432 alone was examined). In six months we found 2 mainnet read breaks, so most days every mainnet cell will be green.
- Failures from removed 11.0.0 names or from packages left by an in-place upgrade (22 of 22 self-hosted miners offline on one subnet [10]) are outside a clean-install check.
- No adopter exists and none is claimed.

## 4. Technical architecture

1. `watch` is scheduled every 5 minutes on GitHub Actions and polls both networks' spec versions and the PyPI release list. Run delay and minute use are not measured; from 12-06 they are logged next to the 19.2-minute minimum lead, with testnet change, detection, verdict and mainnet enactment times per upgrade. Misses are published.
2. `targets` lists netuids from `SubtensorModule.NetworksAdded` and pins from the repos in `SubnetIdentitiesV3`.
3. `probe` runs one job per SDK version and network: it checks the wheel's sha256 against PyPI, installs it, runs the read at head block B with a timeout, makes a raw read at B, and writes one JSON line per cell. Planned volume is about 90 pinned cells plus controls per event and the latest release on every netuid daily; endpoint limits at that volume are not measured.
4. `replay` runs the same job on archive state at fixed blocks and a small fixed netuid set; its read budget is not measured.
5. `merge` writes results, history and notices as JSON to a data branch; `pages` serves them.

## 5. Bittensor integration plan

- Read paths: 11.x `client.subnets.metagraph(netuid, block=B)` [8] and 10.x `Subtensor.metagraph(netuid, block=B)`, each compared with a raw read at B. A 9.x read path does not exist yet (2 active repos).
- Endpoints: head reads use wss://test.finney.opentensor.ai:443 and wss://entrypoint-finney.opentensor.ai:443, cells 2 seconds apart. The replay needs archive state, which entrypoint-finney does not keep: test.finney for testnet, archive.chain.opentensor.ai or the OnFinality public endpoint for mainnet. The opentensor archive hosts refuse historical reads after a few dozen calls. The tool reads chain state and sends no transaction.
- A repo's own hand-written chain client is not exercised.

## 6. Initial roadmap

- 12-06 to 12-13: replay of July 16. Run 10.1.0, 10.2.0, 10.3.0 and 10.5.0 at the four boundary blocks in section 2 and publish version by block with the exception text. If no version fails at the testnet block, the 86.98-hour statement is withdrawn here. If 10.5.0, the largest pin group, passes at every block, we will say so. `targets` and `watch` in Actions, with the delay log started.
- 12-14 to 12-22 (Checkpoint #2): install and import checks; versions widened to the exact pins in the census; event notice and feed; the GitHub Action; census and grid pages; a hand check of census rows for 10 repos; measured detection delay for each upgrade since 12-06.
- 12-23 to 2027-01-12 (final): the record for every upgrade in the period, with misses; replay of census pins on as many of the 12 measured spec pairs as archive limits allow, reported as a count of breaks out of the 56 upgrades in the period, not as a base rate; a decision, with reasons, on an unsigned encode check for `set_weights`; adopter count as measured, including 0.

## 7. What is new

Running several released versions against live networks is a standard compatibility matrix. What this entry adds is running the released SDK versions that subnet repos pin, on each testnet spec change, and mapping each failure to the repos that pin that version. Our GitHub searches found no tool that runs more than one released SDK version against live networks; Discord and paid dashboards were not checked.

- Official checks we found: a metadata drift gate for the current SDK, a 6-hourly smoke suite that checks block finalization, a "Smoke-check testnet" step in the release pipeline before the mainnet proposal (what it runs was not read), an opt-in node binary compatibility check and a breaking-change label [7][14][15]. None of those we read runs older released SDK versions against the chain.
- One subnet repo (SN44) ships its own read-only live-chain smoke script locked to 10.3.0. The Action packages that check for repos without one and adds the spec-change trigger.
- TaoWire [11] rewrites v10 code toward v11 and ships a compatibility layer; the official migration guide [12] maps v10 names to v11. Breaks Today changes no code: it reports whether a pinned release still reads the chain. simnet [13] is a pytest simulator that requires bittensor 11.3 or later.

## Sources (checked 2026-12-04 and 2026-12-05 UTC)

1. https://github.com/macrocosm-os/data-universe/pull/883
2. https://github.com/taostat/blockmachine-validator/pull/22
3. https://github.com/subnet112/minotaur_subnet/pull/895
4. https://github.com/General-Tao-Ventures/cartha-validator/pull/29
5. https://github.com/RaoFoundation/bittensor (archived; README)
6. https://pypi.org/project/bittensor/ (release dates)
7. https://github.com/RaoFoundation/subtensor/blob/main/.github/workflows/release-train.yml
8. https://github.com/RaoFoundation/subtensor/blob/90190e7592e9f6bf0cde13f5014d6ad8971f69ca/sdk/python/bittensor/metagraph.py
9. https://github.com/RaoFoundation/bittensor/blob/b9af04ad3452dde398460d464598837313226101/bittensor/core/chain_data/axon_info.py#L86
10. https://github.com/bitcast-network/bitcast/pull/157
11. https://github.com/anindhabiswas25/TaoWire
12. https://www.bittensor.com/docs/migration
13. https://github.com/sontrh/simnet
14. https://www.bittensor.com/docs/internals/mainnet-clone
15. https://github.com/RaoFoundation/subtensor/blob/24df82f16984c684f0380344c27c3715995cb1dd/.github/workflows/scheduled-smoke-tests.yml and, at the same commit, ts-tests/suites/smoke/test-block-finalization.ts

## Our measurements

- Runs, at https://github.com/bongbongcrypto/breaks-today/actions/runs/ plus the ID: 47176341187 (11.3.8, 2026-12-03), 47308479670 (11.3.8, 12-04), 47308988765 (10.5.0, 12-04), 47309510238 (10.3.0, 12-04), 47309979175 (11.1.0, 12-04). Each run's result files are in `results/`; run logs and artifacts need a GitHub sign-in.
- Blocks: axon scan at testnet 8,581,471 and mainnet 9,642,981; mainnet spec boundaries scanned from 8,200,000 to 9,649,656.
