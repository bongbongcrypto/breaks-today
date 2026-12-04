#!/usr/bin/env python3
"""Breaks Today gate probe.

Reads each target subnet's metagraph with the installed official Bittensor
Python SDK and classifies every read:

  ok      the SDK returned a Metagraph
  red     the SDK raised an exception that is not a timeout or endpoint error
  absent  the SDK says the subnet does not exist
  grey    timeout, connection, endpoint or node (JSON-RPC) error; retried once
          and never counted as red

The call depends on the installed major version:

  11.x  `client.subnets.metagraph(netuid, block=B)` (async `Client`)
  10.x  `Subtensor.metagraph(netuid, block=B)` (sync `Subtensor`)

Each typed read is pinned to one block B. A raw read at the same block, taken
before any axon formatting (11.x: `read("metagraph")`; 10.x: the decoded rows
of `NeuronInfoRuntimeApi.get_neurons_lite`), counts the axons whose ip_type is
not 6 and whose ip is above 2**32-1, so every cell can be matched to the chain
data that the typed read saw at B.

Read-only: no wallet, no keys, no extrinsics. Meant to run on a CI runner.

Subcommands:
  run      typed + raw reads for every target   -> results.jsonl, env.json
  cli      btcli forms for a few targets (diagnostic, not counted) -> cli.jsonl
  summary  markdown table and verdict built from those files -> stdout
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import importlib.metadata
import json
import logging
import os
import platform
import re
import subprocess
import sys
import threading
import time
import traceback

IPV4_MAX = 2**32 - 1
CALL_TIMEOUT_S = 90.0
CONNECT_TIMEOUT_S = 75.0
PACE_S = 2.0
RETRY_WAIT_S = 8.0
BREAKER = 3  # consecutive connect failures before a network's remaining targets are skipped
MSG_IP = re.compile(r"^(\d+) \(>= 2\*\*32\) is not permitted as an IPv4 address")
GREY_TEXT = re.compile(
    r"RpcConnectionError|RpcPolicyError|timed out|HTTP 429|rate limit|could not connect|"
    r"ConnectionClosed|ConnectionRefused|Name or service not known|MaxRetriesExceeded",
    re.IGNORECASE,
)


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def qualname(exc: BaseException) -> str:
    t = type(exc)
    return t.__qualname__ if t.__module__ == "builtins" else f"{t.__module__}.{t.__qualname__}"


def file_sha256(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def load_jsonl(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    with contextlib.suppress(ValueError):
                        rows.append(json.loads(line))
    except OSError:
        pass
    return rows


# --- SDK access -----------------------------------------------------------------


class Sdk:
    """The installed bittensor package plus error classification and frame lookup."""

    def __init__(self):
        import bittensor
        from bittensor import result as res

        self.bt = bittensor
        self.root = os.path.dirname(os.path.realpath(bittensor.__file__))
        grey = [TimeoutError, asyncio.TimeoutError, OSError, res.RpcConnectionError, res.ConnectionNotReady]
        with contextlib.suppress(Exception):
            from bittensor._transport.errors import SubstrateRequestException

            grey.append(SubstrateRequestException)
        with contextlib.suppress(Exception):
            from websockets.exceptions import WebSocketException

            grey.append(WebSocketException)
        self.grey = tuple(grey)
        self.chain_error = res.ChainError

    def classify(self, exc: BaseException):
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            return "grey", "timeout"
        if isinstance(exc, self.grey):
            return "grey", "endpoint"
        if isinstance(exc, self.chain_error):
            return "grey", "node_error"
        return "red", None

    def in_sdk(self, filename: str) -> bool:
        return os.path.realpath(filename).startswith(self.root + os.sep)

    def where(self, frame):
        if frame is None:
            return None
        path = os.path.realpath(frame.filename)
        if path.startswith(self.root + os.sep):
            rel = "bittensor/" + os.path.relpath(path, self.root).replace(os.sep, "/")
        else:
            rel = os.path.basename(path)
        return f"{rel}:{frame.lineno} in {frame.name}"

    def describe(self, exc: BaseException) -> dict:
        tb = traceback.extract_tb(exc.__traceback__)
        sdk_frames = [f for f in tb if self.in_sdk(f.filename)]
        inner = sdk_frames[-1] if sdk_frames else None
        text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        text = text.replace(os.path.dirname(self.root) + os.sep, "site-packages/")
        return {
            "exc_type": qualname(exc),
            "message": str(exc)[:600],
            "sdk_frame": self.where(inner),
            "sdk_line": (inner.line or "").strip() if inner else None,
            "raise_frame": self.where(tb[-1]) if tb else None,
            "traceback": text[-6000:],
        }


async def open_client(sdk: Sdk, network: str):
    # Pinned to the network's public endpoint: no fallback or archive pools.
    client = sdk.bt.Client(network, fallback_endpoints=[], archive_endpoints=[])
    try:
        await asyncio.wait_for(client.connect(), CONNECT_TIMEOUT_S)
    except BaseException:
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(client.close(), 15)
        raise
    return client


async def close_client(client) -> None:
    if client is not None:
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(client.close(), 15)


# --- run ------------------------------------------------------------------------------


def blank_record(target: dict) -> dict:
    return {
        "network": target["network"],
        "netuid": target["netuid"],
        "role": target["role"],
        "status": None,
        "grey_reason": None,
        "stage": None,
        "exc_type": None,
        "message": None,
        "sdk_frame": None,
        "sdk_line": None,
        "raise_frame": None,
        "msg_ip": None,
        "block": None,
        "graph_block": None,
        "duration_s": None,
        "n_neurons": None,
        "n_axons_served": None,
        "attempts": 0,
        "retries": [],
        "endpoint": None,
        "traceback": None,
        "started": utc_now(),
    }


async def typed_read(sdk: Sdk, state: dict, target: dict, deadline: float) -> dict:
    rec = blank_record(target)
    for attempt in (1, 2):
        rec["attempts"] = attempt
        left = deadline - time.monotonic()
        if left < 10:
            rec.update(status="grey", grey_reason="budget", message="probe time budget used up")
            return rec
        if state["connect_failures"] >= BREAKER:
            rec.update(status="grey", grey_reason="endpoint", stage="connect",
                       message=f"skipped after {BREAKER} consecutive connect failures")
            return rec
        stage = "connect"
        t0 = time.monotonic()
        try:
            if state["client"] is None:
                state["client"] = await open_client(sdk, target["network"])
            state["connect_failures"] = 0
            client = state["client"]
            rec["endpoint"] = client.endpoint
            stage = "block"
            block = await asyncio.wait_for(client.block(), min(CALL_TIMEOUT_S, left))
            rec["block"] = block
            stage = "metagraph"
            t0 = time.monotonic()
            budget = max(5.0, min(CALL_TIMEOUT_S, deadline - time.monotonic()))
            graph = await asyncio.wait_for(
                client.subnets.metagraph(target["netuid"], block=block), budget
            )
        except Exception as exc:  # classified below; grey is retried once
            duration = round(time.monotonic() - t0, 2)
            status, reason = sdk.classify(exc)
            info = sdk.describe(exc)
            if status == "grey":
                if stage == "connect":
                    state["connect_failures"] += 1
                await close_client(state["client"])
                state["client"] = None
                if attempt == 1:
                    rec["retries"].append({"grey_reason": reason, "stage": stage,
                                           "exc_type": info["exc_type"], "message": info["message"][:300],
                                           "duration_s": duration})
                    await asyncio.sleep(RETRY_WAIT_S)
                    continue
                rec.update(info)
                rec.update(status="grey", grey_reason=reason, stage=stage, duration_s=duration)
                return rec
            rec.update(info)
            rec.update(status="red", stage=stage, duration_s=duration)
            match = MSG_IP.match(str(exc))
            rec["msg_ip"] = int(match.group(1)) if match else None
            return rec
        rec["duration_s"] = round(time.monotonic() - t0, 2)
        rec["stage"] = "metagraph"
        if graph is None:
            rec["status"] = "absent"  # the SDK's answer for a subnet that does not exist
            return rec
        rec.update(
            status="ok",
            graph_block=graph.block,
            n_neurons=len(graph.neurons),
            n_axons_served=sum(1 for n in graph.neurons if n.axon),
        )
        return rec
    return rec


async def raw_check(sdk: Sdk, state: dict, target: dict, block, deadline: float) -> dict:
    """Raw registry read at the same block: count out-of-range IPv4 axons."""
    client = state["client"]
    if client is None or block is None:
        return {"status": "skipped"}
    left = deadline - time.monotonic()
    if left < 10:
        return {"status": "skipped", "reason": "budget"}
    t0 = time.monotonic()
    try:
        snap = await client.at(block)
        graph = await asyncio.wait_for(snap.read("metagraph", netuid=target["netuid"]),
                                       min(CALL_TIMEOUT_S, left))
    except Exception as exc:
        status, reason = sdk.classify(exc)
        if status == "grey":
            await close_client(state["client"])
            state["client"] = None
        return {"status": "error", "kind": reason or "red", "exc_type": qualname(exc),
                "message": str(exc)[:300], "duration_s": round(time.monotonic() - t0, 2)}
    duration = round(time.monotonic() - t0, 2)
    if not isinstance(graph, dict):
        return {"status": "absent", "duration_s": duration}
    hotkeys = list(graph.get("hotkeys") or [])
    axons = list(graph.get("axons") or [])
    bad, served, unparsed = [], 0, 0
    for uid, axon in enumerate(axons):
        if not isinstance(axon, dict):
            continue
        try:
            ip = int(axon.get("ip") or 0)
            ip_type = int(axon.get("ip_type") or 4)  # same defaulting as the SDK formatter
            port = int(axon.get("port") or 0)
        except (TypeError, ValueError):
            unparsed += 1
            continue
        if not ip:
            continue
        served += 1
        if ip_type != 6 and ip > IPV4_MAX:
            bad.append({"uid": uid, "ip": ip, "ip_type": ip_type, "port": port})
    return {
        "status": "ok",
        "block": int(graph.get("block") or block),
        "neurons": len(hotkeys),
        "axons_len": len(axons),
        "served": served,
        "unparsed": unparsed,
        "bad_count": len(bad),
        "bad": bad[:64],
        "duration_s": duration,
    }


def spread(flagged: list, controls: list) -> list:
    """Interleave controls among flagged targets so a slow endpoint cannot starve them."""
    if not controls:
        return list(flagged)
    step = max(1, len(flagged) // len(controls))
    out, i = [], 0
    for control in controls:
        out.append(control)
        out.extend(flagged[i:i + step])
        i += step
    out.extend(flagged[i:])
    return out


async def run_network(sdk: Sdk, network: str, targets: list, out, deadline: float, env: dict) -> None:
    state = {"client": None, "connect_failures": 0}
    info = {"network": network, "targets": len(targets)}
    env["networks"].append(info)
    try:
        state["client"] = await open_client(sdk, network)
        info["endpoint"] = state["client"].endpoint
        info["spec_version"] = await asyncio.wait_for(state["client"].spec_version(), CALL_TIMEOUT_S)
        info["head_at_start"] = await asyncio.wait_for(state["client"].block(), CALL_TIMEOUT_S)
    except Exception as exc:
        info["connect_error"] = f"{qualname(exc)}: {exc}"[:400]
        await close_client(state["client"])
        state["client"] = None
    for target in targets:
        rec = await typed_read(sdk, state, target, deadline)
        rec["raw"] = await raw_check(sdk, state, target, rec["block"], deadline)
        rec["scan_bad_uids"] = target.get("scan_bad_uids")
        rec["finished"] = utc_now()
        out.write(json.dumps(rec) + "\n")
        out.flush()
        raw = rec["raw"]
        print(
            f"{network:6} {target['netuid']:>4} {target['role']:7} {str(rec['status']):6} "
            f"{rec['grey_reason'] or ''} {rec['exc_type'] or ''} {rec['sdk_frame'] or ''} "
            f"B={rec['block']} {rec['duration_s']}s raw_bad={raw.get('bad_count')} "
            f"neurons={raw.get('neurons')}",
            flush=True,
        )
        await asyncio.sleep(PACE_S)
    await close_client(state["client"])
    info["finished"] = utc_now()


# --- 10.x (sync Subtensor) -----------------------------------------------------------


class NotServed(ConnectionError):
    """The endpoint returned no hash for the block it had just reported."""


ABANDONED: list = []  # worker threads left behind by a timed-out call


async def in_thread(fn, timeout: float):
    """Run a blocking SDK call in its own daemon thread, bounded by `timeout`.

    A timed-out call cannot be cancelled; its thread is left behind and the
    caller drops that connection. Daemon threads do not hold the process open.
    """
    loop = asyncio.get_running_loop()
    fut = loop.create_future()

    def settle(ok: bool, value) -> None:
        if not fut.done():
            if ok:
                fut.set_result(value)
            else:
                fut.set_exception(value)

    def work() -> None:
        try:
            value = fn()
        except BaseException as exc:
            ok, value = False, exc
        else:
            ok = True
        with contextlib.suppress(RuntimeError):  # loop already closed
            loop.call_soon_threadsafe(settle, ok, value)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    try:
        return await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError:
        ABANDONED.append(thread)
        raise


class Sdk10(Sdk):
    """bittensor 10.x: the sync `Subtensor` on async-substrate-interface."""

    def __init__(self):
        # 10.x parses sys.argv when a Subtensor is built and creates wallet
        # folders on import unless READ_ONLY=1. The probe needs neither.
        sys.argv = sys.argv[:1]
        os.environ.setdefault("READ_ONLY", "1")
        import bittensor
        from bittensor.core.subtensor import Subtensor

        self.bt = bittensor
        self.Subtensor = Subtensor
        self.root = os.path.dirname(os.path.realpath(bittensor.__file__))
        self.site = os.path.dirname(self.root)
        grey = [TimeoutError, asyncio.TimeoutError, OSError]
        with contextlib.suppress(Exception):
            from websockets.exceptions import WebSocketException

            grey.append(WebSocketException)
        node = []
        with contextlib.suppress(Exception):
            from async_substrate_interface import errors as asi_errors

            for name in ("SubstrateRequestException", "BlockNotFound"):
                if isinstance(getattr(asi_errors, name, None), type):
                    node.append(getattr(asi_errors, name))
        self.grey = tuple(grey)
        self.node = tuple(node)

    def classify(self, exc: BaseException):
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            return "grey", "timeout"
        if isinstance(exc, self.grey) or type(exc).__name__ == "MaxRetriesExceeded":
            return "grey", "endpoint"
        if isinstance(exc, self.node):
            return "grey", "node_error"
        return "red", None

    def where(self, frame):
        if frame is None:
            return None
        path = os.path.realpath(frame.filename)
        if path.startswith(self.root + os.sep):
            rel = "bittensor/" + os.path.relpath(path, self.root).replace(os.sep, "/")
        elif path.startswith(self.site + os.sep):
            rel = "site-packages/" + os.path.relpath(path, self.site).replace(os.sep, "/")
        else:
            rel = os.path.basename(path)
        return f"{rel}:{frame.lineno} in {frame.name}"


async def open_subtensor(sdk: Sdk10, network: str):
    # No fallback or archive endpoints: 10.x then builds a plain SubstrateInterface
    # on the network's default endpoint.
    return await in_thread(lambda: sdk.Subtensor(network=network), CONNECT_TIMEOUT_S)


async def close_subtensor(sub) -> None:
    if sub is not None:
        with contextlib.suppress(BaseException):
            await in_thread(sub.close, 15)


def graph_facts_v10(graph) -> dict:
    """Counts read off a returned 10.x Metagraph. Best effort: never changes a status."""
    out = {}
    with contextlib.suppress(Exception):
        out["n_neurons"] = len(graph.neurons)
    with contextlib.suppress(Exception):
        out["n_axons_served"] = sum(
            1 for n in graph.neurons if n.axon_info is not None and n.axon_info.is_serving
        )
    with contextlib.suppress(Exception):
        block = graph.block
        out["graph_block"] = int(block.item() if hasattr(block, "item") else block)
    return out


def rendered_bad_v10(graph, bad: list) -> list:
    """What the SDK put in `axon_info` for the neurons the raw read marks out of range."""
    by_uid = {}
    for neuron in graph.neurons:
        with contextlib.suppress(Exception):
            by_uid[int(neuron.uid)] = neuron
    out = []
    for item in bad[:8]:
        axon = getattr(by_uid.get(item["uid"]), "axon_info", None)
        row = {"uid": item["uid"], "raw_ip": item["ip"], "raw_ip_type": item["ip_type"]}
        if axon is not None:
            with contextlib.suppress(Exception):
                row.update(sdk_ip=str(axon.ip), sdk_ip_type=int(axon.ip_type), sdk_port=int(axon.port))
            with contextlib.suppress(Exception):
                row["sdk_ip_str"] = str(axon.ip_str())
        out.append(row)
    return out


async def typed_read_v10(sdk: Sdk10, state: dict, target: dict, deadline: float):
    """`Subtensor.metagraph(netuid, block=B)`. Returns the record and the graph (or None)."""
    rec = blank_record(target)
    rec["block_hash"] = None
    netuid = target["netuid"]
    for attempt in (1, 2):
        rec["attempts"] = attempt
        left = deadline - time.monotonic()
        if left < 10:
            rec.update(status="grey", grey_reason="budget", message="probe time budget used up")
            return rec, None
        if state["connect_failures"] >= BREAKER:
            rec.update(status="grey", grey_reason="endpoint", stage="connect",
                       message=f"skipped after {BREAKER} consecutive connect failures")
            return rec, None
        stage = "connect"
        t0 = time.monotonic()
        try:
            if state["client"] is None:
                state["client"] = await open_subtensor(sdk, target["network"])
            state["connect_failures"] = 0
            sub = state["client"]
            rec["endpoint"] = sub.chain_endpoint
            stage = "block"
            block = int(await in_thread(sub.get_current_block, min(CALL_TIMEOUT_S, left)))
            rec["block"] = block
            # The SDK resolves B to this hash (cached per Subtensor). An empty answer would
            # make every later call read the chain head instead of B, so it is a grey cell.
            block_hash = await in_thread(lambda: sub.get_block_hash(block), min(CALL_TIMEOUT_S, left))
            if not block_hash:
                raise NotServed(f"no block hash for block {block}")
            rec["block_hash"] = str(block_hash)
            stage = "metagraph"
            t0 = time.monotonic()
            budget = max(5.0, min(CALL_TIMEOUT_S, deadline - time.monotonic()))
            graph = await in_thread(lambda: sub.metagraph(netuid, block=block), budget)
        except Exception as exc:  # classified below; grey is retried once
            duration = round(time.monotonic() - t0, 2)
            status, reason = sdk.classify(exc)
            info = sdk.describe(exc)
            if status == "grey":
                if stage == "connect":
                    state["connect_failures"] += 1
                await close_subtensor(state["client"])
                state["client"] = None
                if attempt == 1:
                    rec["retries"].append({"grey_reason": reason, "stage": stage,
                                           "exc_type": info["exc_type"], "message": info["message"][:300],
                                           "duration_s": duration})
                    await asyncio.sleep(RETRY_WAIT_S)
                    continue
                rec.update(info)
                rec.update(status="grey", grey_reason=reason, stage=stage, duration_s=duration)
                return rec, None
            rec.update(info)
            rec.update(status="red", stage=stage, duration_s=duration)
            match = MSG_IP.match(str(exc))
            rec["msg_ip"] = int(match.group(1)) if match else None
            return rec, None
        rec["duration_s"] = round(time.monotonic() - t0, 2)
        rec["stage"] = "metagraph"
        rec["status"] = "ok"  # the SDK returned a Metagraph; nothing below turns this red or grey
        rec.update(graph_facts_v10(graph))
        if not rec.get("n_neurons"):
            # 10.x returns an empty Metagraph for a subnet that does not exist.
            try:
                exists = await in_thread(lambda: sub.subnet_exists(netuid, block=block), 30.0)
            except Exception as exc:
                rec["exists_check"] = f"{qualname(exc)}: {exc}"[:200]
            else:
                rec["exists_check"] = bool(exists)
                if exists is False:
                    rec["status"] = "absent"
                    return rec, None
        return rec, graph
    return rec, None


async def raw_check_v10(sdk: Sdk10, state: dict, target: dict, block, deadline: float) -> dict:
    """Undecorated runtime call at the same block: count out-of-range IPv4 axons.

    `NeuronInfoRuntimeApi.get_neurons_lite` is the call `Subtensor.metagraph`
    builds its neurons from; here its decoded rows are read before any SDK
    formatting of the axon IP.
    """
    sub = state["client"]
    if sub is None or block is None:
        return {"status": "skipped"}
    left = deadline - time.monotonic()
    if left < 10:
        return {"status": "skipped", "reason": "budget"}
    t0 = time.monotonic()
    try:
        result = await in_thread(
            lambda: sub.query_runtime_api("NeuronInfoRuntimeApi", "get_neurons_lite",
                                          [target["netuid"]], block=block),
            min(CALL_TIMEOUT_S, left),
        )
    except Exception as exc:
        status, reason = sdk.classify(exc)
        if status == "grey":
            await close_subtensor(state["client"])
            state["client"] = None
        return {"status": "error", "kind": reason or "red", "exc_type": qualname(exc),
                "message": str(exc)[:300], "duration_s": round(time.monotonic() - t0, 2)}
    duration = round(time.monotonic() - t0, 2)
    rows = getattr(result, "value", result)
    if not isinstance(rows, (list, tuple)):
        return {"status": "absent", "duration_s": duration}
    bad, served, unparsed, axons_len = [], 0, 0, 0
    for index, row in enumerate(rows):
        axon = row.get("axon_info") if isinstance(row, dict) else None
        if not isinstance(axon, dict):
            continue
        axons_len += 1
        try:
            uid = int(row.get("uid", index))
            ip = int(axon.get("ip") or 0)
            ip_type = int(axon.get("ip_type") or 4)  # same rule as the 11.x raw check
            port = int(axon.get("port") or 0)
        except (TypeError, ValueError):
            unparsed += 1
            continue
        if not ip:
            continue
        served += 1
        if ip_type != 6 and ip > IPV4_MAX:
            bad.append({"uid": uid, "ip": ip, "ip_type": ip_type, "port": port})
    return {
        "status": "ok",
        "source": "NeuronInfoRuntimeApi.get_neurons_lite",
        "block": block,
        "neurons": len(rows),
        "axons_len": axons_len,
        "served": served,
        "unparsed": unparsed,
        "bad_count": len(bad),
        "bad": bad[:64],
        "duration_s": duration,
    }


async def run_network_v10(sdk: Sdk10, network: str, targets: list, out, deadline: float, env: dict) -> None:
    state = {"client": None, "connect_failures": 0}
    info = {"network": network, "targets": len(targets)}
    env["networks"].append(info)
    try:
        state["client"] = await open_subtensor(sdk, network)
        info["endpoint"] = state["client"].chain_endpoint
        info["head_at_start"] = int(await in_thread(state["client"].get_current_block, CALL_TIMEOUT_S))
    except Exception as exc:
        info["connect_error"] = f"{qualname(exc)}: {exc}"[:400]
        await close_subtensor(state["client"])
        state["client"] = None
    if state["client"] is not None:
        substrate = state["client"].substrate
        try:
            runtime = await in_thread(
                lambda: substrate.get_block_runtime_info(substrate.get_chain_head()), CALL_TIMEOUT_S
            )
            info["spec_version"] = int(runtime["specVersion"])
        except Exception as exc:
            info["spec_version_error"] = f"{qualname(exc)}: {exc}"[:200]
    for target in targets:
        rec, graph = await typed_read_v10(sdk, state, target, deadline)
        rec["raw"] = await raw_check_v10(sdk, state, target, rec["block"], deadline)
        if graph is not None and rec["raw"].get("bad"):
            with contextlib.suppress(Exception):
                rec["sdk_rendered_bad"] = rendered_bad_v10(graph, rec["raw"]["bad"])
        graph = None
        rec["scan_bad_uids"] = target.get("scan_bad_uids")
        rec["finished"] = utc_now()
        out.write(json.dumps(rec) + "\n")
        out.flush()
        raw = rec["raw"]
        print(
            f"{network:6} {target['netuid']:>4} {target['role']:7} {str(rec['status']):6} "
            f"{rec['grey_reason'] or ''} {rec['exc_type'] or ''} {rec['sdk_frame'] or ''} "
            f"B={rec['block']} {rec['duration_s']}s raw_bad={raw.get('bad_count')} "
            f"neurons={raw.get('neurons')}",
            flush=True,
        )
        await asyncio.sleep(PACE_S)
    await close_subtensor(state["client"])
    info["finished"] = utc_now()


V10_FILES = ("bittensor/core/subtensor.py", "bittensor/core/metagraph.py",
             "bittensor/core/chain_data/axon_info.py", "bittensor/utils/networking.py")
V11_FILES = ("bittensor/metagraph.py", "bittensor/cli/metagraph_view.py")


def collect_env(sdk: Sdk, cfg: dict, targets_path: str = "targets.json") -> dict:
    installed = importlib.metadata.version("bittensor")
    is_v10 = isinstance(sdk, Sdk10)
    # The hashes in targets.json were read from the 11.3.8 wheel; they are compared for that version only.
    hashed = installed == cfg.get("sdk", {}).get("version")
    expected = cfg.get("sdk", {}).get("expected_file_sha256", {}) if hashed else {}
    site = os.path.dirname(sdk.root)
    files = {}
    for rel in (expected if hashed else (V10_FILES if is_v10 else V11_FILES)):
        try:
            with open(os.path.join(site, *rel.split("/")), "rb") as fh:
                files[rel] = hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            files[rel] = None
    versions = {}
    for dist in ("bittensor", "bittensor-core", "websockets", "async-substrate-interface",
                 "cyscale", "scalecodec", "netaddr", "bittensor-wallet", "numpy"):
        with contextlib.suppress(Exception):
            versions[dist] = importlib.metadata.version(dist)
    return {
        "started": utc_now(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "bittensor___version__": getattr(sdk.bt, "__version__", None),
        "dist_versions": versions,
        "expected_version": cfg.get("sdk", {}).get("version"),
        "file_sha256": files,
        "files_match_expected": (bool(expected) and all(files.get(k) == v for k, v in expected.items())
                                 if hashed else None),
        "api": ("Subtensor.metagraph(netuid, block=B)" if is_v10
                else "client.subnets.metagraph(netuid, block=B)"),
        "raw_api": ("Subtensor.query_runtime_api('NeuronInfoRuntimeApi', 'get_neurons_lite', [netuid], block=B)"
                    if is_v10 else "client.at(B).read('metagraph', netuid=netuid)"),
        "targets_sha256": file_sha256(targets_path),
        "runner": {k: os.environ.get(k) for k in ("RUNNER_OS", "RUNNER_ARCH", "ImageOS",
                                                  "ImageVersion", "GITHUB_RUN_ID", "GITHUB_SHA")},
        "settings": {"call_timeout_s": CALL_TIMEOUT_S, "connect_timeout_s": CONNECT_TIMEOUT_S,
                     "pace_s": PACE_S, "retry_wait_s": RETRY_WAIT_S, "retries_on_grey": 1,
                     "endpoints": "network default only (fallback and archive pools off)"},
        "networks": [],
    }


async def run_async(args) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    installed = importlib.metadata.version("bittensor")
    if args.expect_version and installed != args.expect_version:
        print(f"installed bittensor {installed} is not the requested {args.expect_version}", flush=True)
        return 2
    major = installed.split(".")[0]
    if major not in ("10", "11"):
        print(f"no read path for bittensor {installed}", flush=True)
        return 2
    is_v10 = major == "10"
    sdk = Sdk10() if is_v10 else Sdk()
    network_runner = run_network_v10 if is_v10 else run_network
    cfg = load_json(args.targets)
    deadline = time.monotonic() + args.deadline_min * 60
    env = collect_env(sdk, cfg, args.targets)
    with open(args.env, "w", encoding="utf-8") as fh:
        json.dump(env, fh, indent=1)
    print(f"bittensor {env['dist_versions'].get('bittensor')} core {env['dist_versions'].get('bittensor-core')} "
          f"python {env['python']} files_match_expected={env['files_match_expected']}", flush=True)
    by_net: dict[str, dict[str, list]] = {}
    for target in cfg["targets"]:
        by_net.setdefault(target["network"], {"flagged": [], "control": []})[target["role"]].append(target)
    with open(args.out, "w", encoding="utf-8") as out:
        await asyncio.gather(*(
            network_runner(sdk, net, spread(groups["flagged"], groups["control"]), out, deadline, env)
            for net, groups in by_net.items()
        ))
    env["finished"] = utc_now()
    with open(args.env, "w", encoding="utf-8") as fh:
        json.dump(env, fh, indent=1)
    if any(thread.is_alive() for thread in ABANDONED):
        # A timed-out 10.x call is still blocked in its thread; the files are written, so leave now.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    return 0


# --- cli (diagnostic) ----------------------------------------------------------------------


def run_cli(args) -> int:
    cfg = load_json(args.targets) or {}
    deadline = time.monotonic() + args.deadline_min * 60
    child_env = dict(os.environ, NO_COLOR="1", COLUMNS="200", TERM="dumb")
    with open(args.out, "w", encoding="utf-8") as out:
        for network, netuid in cfg.get("cli_checks", []):
            forms = (
                ("btcli subnets metagraph N --json",
                 ["btcli", "subnets", "metagraph", str(netuid), "--network", network, "--json"]),
                ("btcli query metagraph --netuid N --json",
                 ["btcli", "query", "metagraph", "--netuid", str(netuid), "--network", network, "--json"]),
            )
            for form, argv in forms:
                rec = {"network": network, "netuid": netuid, "form": form, "argv": " ".join(argv)}
                left = deadline - time.monotonic()
                if left < 10:
                    rec.update(status="grey", reason="budget")
                else:
                    t0 = time.monotonic()
                    try:
                        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                              timeout=min(75.0, left), env=child_env)
                    except subprocess.TimeoutExpired:
                        rec.update(status="grey", reason="timeout", duration_s=round(time.monotonic() - t0, 2))
                    except OSError as exc:
                        rec.update(status="grey", reason=f"spawn failed: {exc}")
                    else:
                        parsed = None
                        with contextlib.suppress(ValueError):
                            parsed = json.loads(proc.stdout)
                        text = (proc.stderr or "") + "\n" + (proc.stdout or "")[-4000:]
                        ipv4 = "AddressValueError" in text or "is not permitted as an IPv4 address" in text
                        if proc.returncode == 0 and isinstance(parsed, dict):
                            status = "ok"
                        elif GREY_TEXT.search(text) and not ipv4:
                            status = "grey"
                        else:
                            status = "red"
                        rec.update(
                            status=status,
                            rc=proc.returncode,
                            duration_s=round(time.monotonic() - t0, 2),
                            json_ok=isinstance(parsed, dict),
                            n_hotkeys=len(parsed.get("hotkeys") or []) if isinstance(parsed, dict) else None,
                            ipv4_error_text=ipv4,
                            stderr_tail=(proc.stderr or "")[-2000:],
                            stdout_tail=None if isinstance(parsed, dict) else (proc.stdout or "")[-1500:],
                        )
                out.write(json.dumps(rec) + "\n")
                out.flush()
                print(f"cli {network} {netuid} [{form}] -> {rec.get('status')} rc={rec.get('rc')} "
                      f"ipv4_error={rec.get('ipv4_error_text')} hotkeys={rec.get('n_hotkeys')}", flush=True)
                time.sleep(PACE_S)
    return 0


# --- summary -------------------------------------------------------------------------------


def has_signature(rec: dict) -> bool:
    frame = rec.get("sdk_frame") or ""
    return (
        rec.get("status") == "red"
        and rec.get("exc_type") == "ipaddress.AddressValueError"
        and frame.startswith("bittensor/metagraph.py:")
        and frame.endswith(" in _axon_endpoint")
    )


def bad_at_b(rec: dict):
    raw = rec.get("raw") or {}
    return raw.get("bad_count") if raw.get("status") == "ok" else None


def verdict(recs: list) -> dict:
    flagged = [r for r in recs if r["role"] == "flagged"]
    controls = [r for r in recs if r["role"] == "control"]
    judged = [r for r in flagged if r["status"] not in ("grey", None)]
    still_bad = [r for r in judged if (bad_at_b(r) or 0) > 0 or (bad_at_b(r) is None and has_signature(r))]
    drifted = [r for r in judged if bad_at_b(r) == 0]
    unknown = [r for r in judged if bad_at_b(r) is None and not has_signature(r)]
    hits = [r for r in still_bad if has_signature(r)]
    misses = [r for r in still_bad if not has_signature(r)]
    controls_judged = [r for r in controls if r["status"] not in ("grey", None)]
    controls_bad = [r for r in controls_judged if r["status"] != "ok" or (bad_at_b(r) or 0) > 0]
    any_flagged_red_sig = any(has_signature(r) for r in flagged)
    if not judged:
        word = "INCONCLUSIVE"
    elif not any_flagged_red_sig:
        word = "REFUTED"
    elif still_bad and not misses and not controls_bad and not unknown:
        word = "CONFIRMED"
    else:
        word = "PARTLY"
    return {
        "word": word,
        "flagged_total": len(flagged),
        "flagged_grey": len(flagged) - len(judged),
        "flagged_still_bad_at_B": len(still_bad),
        "flagged_red_with_signature": len(hits),
        "flagged_still_bad_but_not_signature": [(r["netuid"], r["status"], r.get("exc_type")) for r in misses],
        "flagged_no_bad_axon_at_B": [(r["netuid"], r["status"]) for r in drifted],
        "flagged_raw_unknown": [(r["netuid"], r["status"]) for r in unknown],
        "flagged_status_counts": count_status(flagged),
        "controls_total": len(controls),
        "controls_status_counts": count_status(controls),
        "controls_not_green": [(r["network"], r["netuid"], r["status"], r.get("exc_type")) for r in controls_bad],
    }


def count_status(rows: list) -> dict:
    out: dict[str, int] = {}
    for r in rows:
        out[r.get("status") or "missing"] = out.get(r.get("status") or "missing", 0) + 1
    return out


def summarize(args) -> int:
    cfg = load_json(args.targets) or {}
    recs = load_jsonl(args.results)
    clis = load_jsonl(args.cli)
    env = load_json(args.env) or {}
    order = {(t["network"], t["netuid"]): i for i, t in enumerate(cfg.get("targets", []))}
    recs.sort(key=lambda r: order.get((r["network"], r["netuid"]), 10**6))
    p = print
    versions = env.get("dist_versions", {})
    if versions.get("bittensor") not in (None, cfg.get("sdk", {}).get("version")):
        summarize_column(recs, env)
        return summarize_cli(clis)
    p(f"## Breaks Today gate: bittensor {versions.get('bittensor')} metagraph reads")
    p("")
    p(f"- Python {env.get('python')}, bittensor-core {versions.get('bittensor-core')}, "
      f"websockets {versions.get('websockets')}; installed metagraph.py and cli/metagraph_view.py match the "
      f"hashes read before the run: **{env.get('files_match_expected')}**")
    for net in env.get("networks", []):
        p(f"- `{net.get('network')}`: endpoint {net.get('endpoint')}, runtime spec {net.get('spec_version')}, "
          f"head at start {net.get('head_at_start')}" + (f", connect error: {net['connect_error']}"
                                                        if net.get("connect_error") else ""))
    p(f"- Call: `client.subnets.metagraph(netuid, block=B)`; raw check: `client.at(B).read(\"metagraph\")`; "
      f"timeout {env.get('settings', {}).get('call_timeout_s')} s per call, grey retried once.")
    p("")
    if not recs:
        p("**No results file. The probe step did not write any rows.**")
    else:
        v = verdict(recs)
        p(f"### Verdict: {v['word']}")
        p("")
        p(f"- Flagged testnet subnets: {v['flagged_total']} total, {v['flagged_grey']} grey, "
          f"{v['flagged_still_bad_at_B']} still hold an out-of-range IPv4 axon at B, "
          f"{v['flagged_red_with_signature']} red with `ipaddress.AddressValueError` in `_axon_endpoint`. "
          f"Status counts: {v['flagged_status_counts']}")
        p(f"- Flagged but still-bad cells without that signature: {v['flagged_still_bad_but_not_signature'] or 'none'}")
        p(f"- Flagged with no out-of-range axon at B (chain changed since the scan): {v['flagged_no_bad_axon_at_B'] or 'none'}")
        p(f"- Flagged with the raw check unavailable: {v['flagged_raw_unknown'] or 'none'}")
        p(f"- Controls: {v['controls_total']} total, status counts {v['controls_status_counts']}; "
          f"not green: {v['controls_not_green'] or 'none'}")
        sum_neurons = sum((r.get("raw") or {}).get("neurons") or 0 for r in recs if r["role"] == "flagged")
        sum_bad = sum(bad_at_b(r) or 0 for r in recs if r["role"] == "flagged")
        p(f"- Raw check totals over the flagged subnets: {sum_bad} out-of-range IPv4 axons, {sum_neurons} neurons.")
        p("")
        p("Rule fixed before the run: CONFIRMED when every non-grey flagged subnet that still holds an out-of-range "
          "IPv4 axon at B is red with `ipaddress.AddressValueError` raised from `bittensor/metagraph.py` "
          "`_axon_endpoint`, and every non-grey control is green with no such axon. REFUTED when no flagged subnet "
          "is red with that signature. PARTLY otherwise. Grey cells are excluded and counted separately.")
        p("")
        p("| network | netuid | role | status | exception type | first SDK frame | block B | s | out-of-range axons at B (uids) | scan uids | neurons |")
        p("|---|---|---|---|---|---|---|---|---|---|---|")
        for r in recs:
            raw = r.get("raw") or {}
            uids = ",".join(str(b["uid"]) for b in raw.get("bad", [])[:12])
            if raw.get("bad_count", 0) > 12:
                uids += ",..."
            raw_cell = (f"{raw.get('bad_count')} ({uids})" if raw.get("status") == "ok" and raw.get("bad_count")
                        else (str(raw.get("bad_count")) if raw.get("status") == "ok"
                              else f"{raw.get('status')} {raw.get('exc_type') or ''}".strip()))
            scan = r.get("scan_bad_uids")
            scan_cell = (",".join(map(str, scan[:12])) + (",..." if len(scan) > 12 else "")) if scan else ""
            frame = r.get("sdk_frame") or (f"{r.get('grey_reason')} at {r.get('stage')}" if r["status"] == "grey" else "")
            p(f"| {r['network']} | {r['netuid']} | {r['role']} | {r['status']} | {r.get('exc_type') or ''} | "
              f"{frame} | {r.get('block')} | {r.get('duration_s')} | {raw_cell} | {scan_cell} | "
              f"{raw.get('neurons') if raw.get('status') == 'ok' else (r.get('n_neurons') or '')} |")
        red = [r for r in recs if r["status"] == "red"]
        if red:
            r = red[0]
            raw = r.get("raw") or {}
            first_bad = (raw.get("bad") or [{}])[0]
            p("")
            p(f"### Example red cell: {r['network']} netuid {r['netuid']}")
            p("")
            p(f"- Exception: `{r.get('exc_type')}: {r.get('message')}`")
            p(f"- First SDK frame: `{r.get('sdk_frame')}`: `{r.get('sdk_line')}`")
            p(f"- Raised at: `{r.get('raise_frame')}`; block B {r.get('block')}")
            p(f"- Value in the message vs first out-of-range axon at B: {r.get('msg_ip')} vs uid "
              f"{first_bad.get('uid')} ip {first_bad.get('ip')} ip_type {first_bad.get('ip_type')} "
              f"(match: {r.get('msg_ip') is not None and r.get('msg_ip') == first_bad.get('ip')})")
            p("")
            p("<details><summary>Traceback</summary>")
            p("")
            p("```")
            p(r.get("traceback") or "")
            p("```")
            p("</details>")
    return summarize_cli(clis)


def summarize_cli(clis: list) -> int:
    p = print
    if clis:
        p("")
        p("### CLI forms (diagnostic, not counted in the verdict)")
        p("")
        p("| network | netuid | command | status | exit code | IPv4 error text | hotkeys in JSON | s |")
        p("|---|---|---|---|---|---|---|---|")
        for c in clis:
            p(f"| {c['network']} | {c['netuid']} | `{c['form']}` | {c.get('status')} | {c.get('rc')} | "
              f"{c.get('ipv4_error_text')} | {c.get('n_hotkeys')} | {c.get('duration_s')} |")
    return 0


def summarize_column(recs: list, env: dict) -> int:
    """Summary for a version other than the gate version: counts only, no gate verdict."""
    p = print
    versions = env.get("dist_versions", {})
    p(f"## Breaks Today version column: bittensor {versions.get('bittensor')} metagraph reads")
    p("")
    p(f"- Python {env.get('python')}; installed: "
      + ", ".join(f"{k} {v}" for k, v in versions.items() if k != "bittensor"))
    for net in env.get("networks", []):
        p(f"- `{net.get('network')}`: endpoint {net.get('endpoint')}, runtime spec {net.get('spec_version')}, "
          f"head at start {net.get('head_at_start')}" + (f", connect error: {net['connect_error']}"
                                                        if net.get("connect_error") else ""))
    p(f"- Call: `{env.get('api')}`; raw check: `{env.get('raw_api')}`; "
      f"timeout {env.get('settings', {}).get('call_timeout_s')} s per call, grey retried once.")
    p(f"- Same targets file as every other version: sha256 `{env.get('targets_sha256')}`. "
      "The gate verdict of the 11.3.8 run is not computed for this version.")
    p("")
    if not recs:
        p("**No results file. The probe step did not write any rows.**")
        return 0
    flagged = [r for r in recs if r["role"] == "flagged"]
    controls = [r for r in recs if r["role"] == "control"]
    still_bad = [r for r in flagged if (bad_at_b(r) or 0) > 0]
    p(f"- Flagged testnet subnets: {len(flagged)} total, status counts {count_status(flagged)}; "
      f"{len(still_bad)} hold an out-of-range IPv4 axon at B, of which status counts {count_status(still_bad)}.")
    p(f"- Controls: {len(controls)} total, status counts {count_status(controls)}.")
    reds: dict[str, int] = {}
    for r in recs:
        if r["status"] == "red":
            key = f"{r.get('exc_type')} at {r.get('sdk_frame')} (stage {r.get('stage')}, {r['role']})"
            reds[key] = reds.get(key, 0) + 1
    for key, n in sorted(reds.items(), key=lambda kv: -kv[1]):
        p(f"- Red: {n} x `{key}`")
    greys: dict[str, int] = {}
    for r in recs:
        if r["status"] == "grey":
            key = f"{r.get('grey_reason')} at {r.get('stage')}: {r.get('exc_type')}: {(r.get('message') or '')[:160]}"
            greys[key] = greys.get(key, 0) + 1
    for key, n in sorted(greys.items(), key=lambda kv: -kv[1]):
        p(f"- Grey: {n} x `{key}`")
    p("")
    p("| network | netuid | role | status | exception type | first SDK frame | block B | s | out-of-range axons at B (uids) | SDK value for the first such axon | neurons |")
    p("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in recs:
        raw = r.get("raw") or {}
        uids = ",".join(str(b["uid"]) for b in raw.get("bad", [])[:12])
        if raw.get("bad_count", 0) > 12:
            uids += ",..."
        raw_cell = (f"{raw.get('bad_count')} ({uids})" if raw.get("status") == "ok" and raw.get("bad_count")
                    else (str(raw.get("bad_count")) if raw.get("status") == "ok"
                          else f"{raw.get('status')} {raw.get('exc_type') or ''}".strip()))
        shown = (r.get("sdk_rendered_bad") or [{}])[0]
        shown_cell = (f"`{shown.get('sdk_ip')}` ip_type {shown.get('sdk_ip_type')} (raw ip {shown.get('raw_ip')})"
                      if shown.get("sdk_ip") is not None else "")
        frame = r.get("sdk_frame") or (f"{r.get('grey_reason')} at {r.get('stage')}" if r["status"] == "grey" else "")
        p(f"| {r['network']} | {r['netuid']} | {r['role']} | {r['status']} | {r.get('exc_type') or ''} | "
          f"{frame} | {r.get('block')} | {r.get('duration_s')} | {raw_cell} | {shown_cell} | "
          f"{raw.get('neurons') if raw.get('status') == 'ok' else (r.get('n_neurons') or '')} |")
    red = [r for r in recs if r["status"] == "red"]
    if red:
        r = red[0]
        p("")
        p(f"### Example red cell: {r['network']} netuid {r['netuid']}")
        p("")
        p(f"- Exception: `{r.get('exc_type')}: {r.get('message')}`")
        p(f"- First SDK frame: `{r.get('sdk_frame')}`: `{r.get('sdk_line')}`")
        p(f"- Raised at: `{r.get('raise_frame')}`; stage {r.get('stage')}; block B {r.get('block')}")
        p("")
        p("<details><summary>Traceback</summary>")
        p("")
        p("```")
        p(r.get("traceback") or "")
        p("```")
        p("</details>")
    return 0


# --- entry -----------------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("--targets", default="targets.json")
    run.add_argument("--out", default="results.jsonl")
    run.add_argument("--env", default="env.json")
    run.add_argument("--deadline-min", type=float, default=11.0)
    run.add_argument("--expect-version", default=None,
                     help="stop before any read unless this bittensor version is installed")
    cli = sub.add_parser("cli")
    cli.add_argument("--targets", default="targets.json")
    cli.add_argument("--out", default="cli.jsonl")
    cli.add_argument("--deadline-min", type=float, default=5.0)
    summ = sub.add_parser("summary")
    summ.add_argument("--targets", default="targets.json")
    summ.add_argument("--results", default="results.jsonl")
    summ.add_argument("--cli", default="cli.jsonl")
    summ.add_argument("--env", default="env.json")
    args = ap.parse_args()
    if args.cmd == "run":
        return asyncio.run(run_async(args))
    if args.cmd == "cli":
        return run_cli(args)
    return summarize(args)


if __name__ == "__main__":
    sys.exit(main())
