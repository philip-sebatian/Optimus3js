"""Generate random pickup-and-delivery scenarios and solve them via cuOpt.

Users choose how many depots and stores to include. Each store is matched to its
nearest depot for pickup, and the resulting PDP instance is posted to the cuOpt
REST server so we can print the optimized routes.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Set, Tuple

import requests

try:
    import msgpack  # type: ignore
except ImportError:  # pragma: no cover - optional dependency
    msgpack = None

DEFAULT_BASE_URL = os.environ.get("CUOPT_BASE_URL", "http://localhost:8000")
DEFAULT_ENDPOINT = "/cuopt/request"
DEFAULT_HEADERS: Mapping[str, str] = {
    "Content-Type": "application/json",
    "X-Client-Version": "25.08",
}
DEFAULT_TIMEOUT = 30  # seconds

CONSOLE_DEPOT_SET: Set[int] = set()
CONSOLE_TASK_LABELS: Dict[int, str] = {}
CONSOLE_TASK_INFO: Dict[int, Dict[str, Any]] = {}




class CuOptClient:
    """Convenience wrapper that posts JSON to a cuOpt REST endpoint."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        headers: Mapping[str, str] = DEFAULT_HEADERS,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers)
        self.timeout = timeout
        self.session = requests.Session()

    def post(self, endpoint: str, payload: Mapping[str, Any]) -> requests.Response:
        url = f"{self.base_url}{endpoint}" if endpoint.startswith("/") else f"{self.base_url}/{endpoint}"
        response = self.session.post(url, json=payload, headers=self.headers, timeout=self.timeout)
        return response

    def get(self, endpoint: str, headers: Mapping[str, str] | None = None) -> requests.Response:
        url = f"{self.base_url}{endpoint}" if endpoint.startswith("/") else f"{self.base_url}/{endpoint}"
        merged_headers = dict(self.headers)
        if headers:
            merged_headers.update(headers)
        response = self.session.get(url, headers=merged_headers, timeout=self.timeout)
        return response

    def get_status(self, request_id: str) -> requests.Response:
        return self.get(f"/cuopt/request/{request_id}")


def generate_coordinates(rng: random.Random, count: int, scale: float) -> List[Tuple[float, float]]:
    return [(round(rng.uniform(0, scale), 3), round(rng.uniform(0, scale), 3)) for _ in range(count)]


def build_distance_matrix(nodes: Mapping[int, Sequence[float]]) -> List[List[float]]:
    ordered_keys = sorted(nodes.keys())
    matrix: List[List[float]] = []
    for src in ordered_keys:
        x1, y1 = nodes[src]
        row: List[float] = []
        for dst in ordered_keys:
            x2, y2 = nodes[dst]
            row.append(round(math.dist((x1, y1), (x2, y2)), 3))
        matrix.append(row)
    return matrix


def assign_stores_to_depots(
    distance_matrix: List[List[float]],
    depot_indices: Sequence[int],
    store_indices: Sequence[int],
    store_demands: Sequence[int],
    depot_capacities: Mapping[int, int],
) -> Tuple[Dict[int, int], List[Dict[str, int]], Dict[int, int]]:
    """Assign each store to the nearest depot that still has enough stock."""
    assignments: Dict[int, int] = {}
    remaining_capacity: Dict[int, int] = {
        int(depot): int(depot_capacities.get(depot, 0)) for depot in depot_indices
    }
    store_indices_list = list(store_indices)
    store_info: List[Tuple[int, int, int]] = [
        (store_node, int(store_demands[idx]), idx) for idx, store_node in enumerate(store_indices_list)
    ]
    store_info.sort(key=lambda entry: (-entry[1], entry[0]))

    stock_events: List[Dict[str, int]] = []
    for store_node, demand, store_idx in store_info:
        candidate_depots = sorted(depot_indices, key=lambda depot: distance_matrix[depot][store_node])
        assigned_depot: int | None = None
        for depot in candidate_depots:
            if remaining_capacity.get(depot, 0) >= demand:
                remaining_capacity[depot] = remaining_capacity.get(depot, 0) - demand
                assignments[store_node] = depot
                stock_events.append(
                    {
                        "store_node": int(store_node),
                        "store_index": int(store_idx),
                        "depot_node": int(depot),
                        "demand": int(demand),
                        "remaining_stock": int(remaining_capacity[depot]),
                    }
                )
                assigned_depot = depot
                break
        if assigned_depot is None:
            raise RuntimeError(
                f"No depot capacity available for store {store_node} with demand {demand}."
            )
    return assignments, stock_events, dict(remaining_capacity)



def build_random_payload(
    num_depots: int,
    num_stores: int,
    max_demand: int,
    coordinate_scale: float,
    total_vehicle_count: int,
    seed: int,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    rng = random.Random(seed)

    rng = random.Random(seed)

    depot_coords: List[Tuple[float, float]] = generate_coordinates(rng, num_depots, coordinate_scale)

    store_coords = generate_coordinates(rng, num_stores, coordinate_scale)

    nodes: Dict[int, Tuple[float, float]] = {}
    for idx, coord in enumerate(depot_coords):
        nodes[idx] = coord
    for offset, coord in enumerate(store_coords, start=num_depots):
        nodes[offset] = coord

    distance_matrix = build_distance_matrix(nodes)
    max_distance_entry = max(max(row) for row in distance_matrix if row)
    desired_max_leg = max(40.0, coordinate_scale * 0.6)
    if max_distance_entry > desired_max_leg and max_distance_entry > 0:
        scale_factor = max_distance_entry / desired_max_leg
        for r_idx, row in enumerate(distance_matrix):
            for c_idx, value in enumerate(row):
                distance_matrix[r_idx][c_idx] = round(value / scale_factor, 3)

    store_demands = [rng.randint(1, max_demand) for _ in range(num_stores)]

    depot_indices = list(range(num_depots))
    store_indices = list(range(num_depots, num_depots + num_stores))

    total_store_demand = sum(store_demands)
    max_store_demand = max(store_demands) if store_demands else 0
    base_min_capacity = max(max_store_demand, 1)

    depot_capacity_map: Dict[int, int] = {depot: base_min_capacity for depot in depot_indices}

    slack = max(num_depots, int(total_store_demand * 0.1))
    target_total_capacity = (
        max(total_store_demand + slack, base_min_capacity * len(depot_indices))
        if depot_indices
        else 0
    )
    remaining_capacity_to_distribute = target_total_capacity - sum(depot_capacity_map.values())
    if remaining_capacity_to_distribute > 0 and depot_indices:
        weights = [rng.random() for _ in depot_indices]
        weight_sum = sum(weights)
        pending = remaining_capacity_to_distribute
        for idx, depot in enumerate(depot_indices):
            if idx == len(depot_indices) - 1:
                add = pending
            elif weight_sum > 0:
                add = int(round(remaining_capacity_to_distribute * weights[idx] / weight_sum))
                add = max(min(add, pending), 0)
            else:
                slots_left = len(depot_indices) - idx
                add = pending // max(slots_left, 1)
            depot_capacity_map[depot] += add
            pending -= add
            pending = max(pending, 0)
        if pending > 0 and depot_indices:
            depot_capacity_map[depot_indices[-1]] += pending

    assignments, stock_events, remaining_stock = assign_stores_to_depots(
        distance_matrix,
        depot_indices,
        store_indices,
        store_demands,
        depot_capacity_map,
    )

    task_locations: List[int] = []
    task_ids: List[str] = []
    demands: List[int] = []
    pickup_delivery_pairs: List[List[int]] = []
    service_times: List[int] = []
    task_info_lookup: Dict[int, Dict[str, Any]] = {}

    total_demand_per_depot = {depot: 0 for depot in depot_indices}
    max_demand_per_depot = {depot: 0 for depot in depot_indices}

    for store_offset, store_node in enumerate(store_indices):
        demand_value = store_demands[store_offset]
        depot_node = assignments[store_node]

        pickup_index = len(task_locations)
        task_locations.append(depot_node)
        task_ids.append(f"Pickup-{store_offset}")
        demands.append(demand_value)
        service_times.append(0)
        task_info_lookup[pickup_index] = {
            "type": "pickup",
            "store_index": store_offset,
            "store_node": int(store_node),
            "depot_node": int(depot_node),
            "demand": int(demand_value),
        }

        drop_index = len(task_locations)
        task_locations.append(store_node)
        task_ids.append(f"Drop-{store_offset}")
        demands.append(-demand_value)
        service_times.append(0)
        task_info_lookup[drop_index] = {
            "type": "drop",
            "store_index": store_offset,
            "store_node": int(store_node),
            "depot_node": int(depot_node),
            "demand": int(demand_value),
        }

        pickup_delivery_pairs.append([pickup_index, drop_index])
        total_demand_per_depot[depot_node] += demand_value
        if demand_value > max_demand_per_depot[depot_node]:
            max_demand_per_depot[depot_node] = demand_value

    vehicle_ids: List[str] = []
    vehicle_locations: List[List[int]] = []
    vehicle_capacities: List[int] = []
    vehicle_time_windows: List[List[int]] = []
    capacity_buffer = 0.2

    min_vehicle_count = max(num_depots, 1)
    vehicle_slots = max(total_vehicle_count, min_vehicle_count)
    base_per_depot = vehicle_slots // num_depots if num_depots else vehicle_slots
    remainder = vehicle_slots % num_depots if num_depots else 0

    for depot in depot_indices:
        per_depot = base_per_depot
        if remainder > 0:
            per_depot += 1
            remainder -= 1
        per_depot = max(per_depot, 1)

        peak = max_demand_per_depot.get(depot, 0)
        total_for_depot = total_demand_per_depot.get(depot, 0)
        for v in range(per_depot):
            vehicle_ids.append(f"veh-{depot + 1}-{v + 1}")
            vehicle_locations.append([depot, depot])
            share = (total_for_depot / per_depot) if per_depot else total_for_depot
            base_capacity = max(float(peak), float(share))
            if base_capacity > 0:
                capacity = int(math.ceil(base_capacity * (1.0 + capacity_buffer)))
            else:
                capacity = max(1, int(math.ceil(max_demand * (1.0 + capacity_buffer))))
            vehicle_capacities.append(capacity)
            vehicle_time_windows.append([0, 480])

    payload: Dict[str, Any] = {
        "cost_matrix_data": {"data": {"0": distance_matrix}},
        "travel_time_matrix_data": {"data": {"0": distance_matrix}},
        "fleet_data": {
            "vehicle_locations": vehicle_locations,
            "vehicle_ids": vehicle_ids,
            "capacities": [vehicle_capacities],
            "vehicle_time_windows": vehicle_time_windows,
        },
        "task_data": {
            "task_locations": task_locations,
            "task_ids": task_ids,
            "demand": [demands],
            "service_times": service_times,
            "pickup_and_delivery_pairs": pickup_delivery_pairs,
        },
        "solver_config": {
            "time_limit": 60,
            "objectives": {
                "vehicle_fixed_cost": 1,
            },
        },
    }

    metadata = {
        "nodes": nodes,
        "store_demands": store_demands,
        "assignments": {store: depot for store, depot in assignments.items()},
        "distance_matrix": distance_matrix,
        "depot_indices": depot_indices,
        "store_indices": store_indices,
        "depot_stock": depot_capacity_map,
        "depot_stock_events": stock_events,
        "depot_stock_remaining": remaining_stock,
        "task_info": task_info_lookup,
    }

    return payload, metadata


def wait_for_solution(
    client: CuOptClient,
    request_id: str,
    poll_interval: float,
    timeout: float,
) -> requests.Response | None:
    """Poll the cuOpt server until the request finishes and return the solution."""

    deadline = time.monotonic() + timeout
    last_status: str | None = None

    while True:
        status_response = client.get_status(request_id)
        if not status_response.ok:
            print("Status check failed:")
            print_response(status_response)
            return None

        status_text = _clean_status_text(status_response.text)
        if status_text != last_status:
            print(f"Status: {status_text}")
            last_status = status_text

        if status_text == "completed":
            solution_response = client.get(
                f"/cuopt/solution/{request_id}", headers={"Accept": "application/json"}
            )
            return solution_response
        if status_text in {"aborted", "failed"}:
            print(f"Request ended with status '{status_text}'.")
            return None

        if time.monotonic() > deadline:
            print("Timed out waiting for solution.")
            return None

        time.sleep(poll_interval)





def _clean_status_text(raw: str) -> str:
    cleaned = raw.strip().strip('"').strip("'")
    cleaned = cleaned.strip("\ufeff").strip("\u00a9")
    cleaned = cleaned.lower()
    cleaned = "".join(ch for ch in cleaned if ch.isalpha())
    return cleaned or "unknown"


def _decode_body(response: requests.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        pass

    content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if content_type in {"application/vnd.msgpack", "application/x-msgpack"}:
        if msgpack is None:
            print("Response is msgpack; install 'msgpack' or request JSON from the server.")
            return None
        try:
            return msgpack.unpackb(response.content, raw=False)
        except Exception as exc:  # pragma: no cover - defensive
            print(f"Failed to decode msgpack response: {exc}")
            return None

    print("Response body is not JSON:")
    try:
        print(response.text)
    except Exception:
        print("<unreadable body>")
    return None


def _capture_response(response: requests.Response, run_log: Dict[str, Any]) -> Any:
    try:
        data = response.json()
    except ValueError:
        try:
            text_body = response.text
        except Exception:
            text_body = None
        data = {"raw_text": text_body}
    run_log["solution"] = data
    try:
        run_log["response_headers"] = dict(response.headers)
    except Exception:
        pass
    try:
        elapsed = response.elapsed.total_seconds()  # type: ignore[attr-defined]
    except Exception:
        elapsed = None
    if elapsed is not None:
        run_log["response_elapsed"] = elapsed
    return data



def _write_run_log(run_log: Dict[str, Any]) -> None:
    payload_path_str = run_log.get("payload_path")
    if payload_path_str:
        try:
            base_path = Path(str(payload_path_str))
        except Exception:
            base_path = Path.cwd() / f"cuopt_run_{int(time.time())}"
        log_path = base_path.with_name(base_path.stem + "_runlog.json")
    else:
        log_path = (Path.cwd() / f"cuopt_runlog_{int(time.time())}.json").resolve()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        run_log["run_log_path"] = str(log_path.resolve())
        with log_path.open("w", encoding="utf-8") as fh:
            json.dump(run_log, fh, indent=2)
    except Exception as exc:
        print(f"Failed to write run log: {exc}")



def print_response(response: requests.Response) -> Any:
    print(f"HTTP {response.status_code}")

    data = _decode_body(response)
    if data is None:
        return None

    print(json.dumps(data, indent=2))
    pretty_routes = extract_routes(data)
    if pretty_routes:
        print("\nExtracted routes:")
        for vehicle_id, stops in pretty_routes.items():
            formatted = " → ".join(_format_stop_sequence(stops))
            print(f"Vehicle {vehicle_id}: {formatted}")
    return data


def extract_routes(data: Mapping[str, Any]) -> Dict[str, List[int]]:
    """Pull a best-effort route dictionary out of a cuOpt response."""

    routes: Dict[str, List[int]] = {}
    if "routes" in data and isinstance(data["routes"], Mapping):
        for key, stops in data["routes"].items():
            stop_ids = _coerce_stop_sequence(stops)
            if stop_ids:
                routes[str(key)] = stop_ids
    elif "solution" in data and isinstance(data["solution"], Mapping):
        if "routes" in data["solution"] and isinstance(data["solution"]["routes"], Sequence):
            for route in data["solution"]["routes"]:
                if isinstance(route, Mapping):
                    vid = str(route.get("vehicle_id", len(routes)))
                    stop_ids = _coerce_stop_sequence(route.get("stops") or route.get("route"))
                    if stop_ids:
                        routes[vid] = stop_ids
    elif "assignments" in data and isinstance(data["assignments"], Sequence):
        for idx, assignment in enumerate(data["assignments"]):
            if isinstance(assignment, Mapping):
                vid = str(assignment.get("vehicle_id", idx))
                stop_ids = _coerce_stop_sequence(assignment.get("stops") or assignment.get("route"))
                if stop_ids:
                    routes[vid] = stop_ids
    elif "response" in data and isinstance(data["response"], Mapping):
        solver_resp = data["response"].get("solver_response")
        if isinstance(solver_resp, Mapping):
            vehicle_data = solver_resp.get("vehicle_data")
            if isinstance(vehicle_data, Mapping):
                for vid, info in vehicle_data.items():
                    if isinstance(info, Mapping):
                        stop_ids = _coerce_stop_sequence(info.get("route"))
                        if stop_ids:
                            routes[str(vid)] = stop_ids
    return routes


def _coerce_stop_sequence(value: Any) -> List[int]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        stops: List[int] = []
        for entry in value:
            if isinstance(entry, Mapping) and "task_index" in entry:
                stops.append(int(entry["task_index"]))
            elif isinstance(entry, Mapping) and "stop_index" in entry:
                stops.append(int(entry["stop_index"]))
            else:
                try:
                    stops.append(int(entry))
                except (TypeError, ValueError):
                    return []
        return stops
    return []


def _format_stop_sequence(stops: Sequence[int]) -> List[str]:
    if not stops:
        return []
    if len(stops) == 1:
        label = _format_stop_label(stops[0]) or f"Stop {stops[0]}"
        return [label]
    transitions: List[str] = []
    for idx in range(1, len(stops)):
        prev_node = stops[idx - 1]
        next_node = stops[idx]
        prev_label = _format_stop_label(prev_node) or f"Stop {prev_node}"
        next_label = _format_stop_label(next_node) or f"Stop {next_node}"
        transitions.append(f"{prev_label} -> {next_label}")
    return transitions


def _format_stop_label(node_index: int) -> str | None:
    if node_index in CONSOLE_TASK_LABELS:
        return CONSOLE_TASK_LABELS[node_index]
    if node_index in CONSOLE_DEPOT_SET:
        return f"Depot {node_index}"
    return f"Store {node_index}"


def export_scenario(
    path: Path,
    payload: Mapping[str, Any],
    metadata: Mapping[str, Any],
    solution: Mapping[str, Any],
) -> None:
    solver_response = (
        solution.get("response", {})
        .get("solver_response", {})
    )
    vehicle_data = solver_response.get("vehicle_data", {})

    depot_set = set(metadata.get("depot_indices", []))
    nodes: Mapping[int, Sequence[float]] = metadata.get("nodes", {})

    task_demands: Dict[str, int] = {}
    task_data = payload.get("task_data", {}) if isinstance(payload, Mapping) else {}
    task_ids = task_data.get("task_ids", []) if isinstance(task_data, Mapping) else []
    demands_matrix = task_data.get("demand", []) if isinstance(task_data, Mapping) else []
    if task_ids and demands_matrix and isinstance(demands_matrix, Sequence):
        demand_row = demands_matrix[0] if demands_matrix else []
        for tid, demand in zip(task_ids, demand_row):
            task_demands[str(tid)] = int(demand)

    nodes_export = {
        str(idx): {
            "x": coords[0],
            "y": coords[1],
            "type": "depot" if idx in depot_set else "store",
        }
        for idx, coords in nodes.items()
    }

    routes_export: List[Dict[str, Any]] = []
    for vehicle_id, data in vehicle_data.items():
        route_entry = {
            "vehicle_id": vehicle_id,
            "node_path": data.get("route", []),
            "arrival_times": data.get("arrival_stamp", []),
            "task_ids": data.get("task_id", []),
            "type_sequence": data.get("type", []),
        }
        routes_export.append(route_entry)

    export_data = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "nodes": nodes_export,
        "distance_matrix": metadata.get("distance_matrix"),
        "store_demands": metadata.get("store_demands"),
        "assignments": metadata.get("assignments"),
        "depot_indices": metadata.get("depot_indices"),
        "store_indices": metadata.get("store_indices"),
        "depot_stock": metadata.get("depot_stock"),
        "depot_stock_events": metadata.get("depot_stock_events"),
        "depot_stock_remaining": metadata.get("depot_stock_remaining"),
        "payload": payload,
        "routes": routes_export,
        "solver": {
            "status": solver_response.get("status"),
            "cost": solver_response.get("solution_cost"),
            "objective_values": solver_response.get("objective_values"),
            "warnings": solution.get("warnings", []),
        },
        "task_demands": task_demands,
        "task_info": metadata.get("task_info"),
    }

    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(export_data, fh, indent=2)
    print(f"Wrote scenario export to {path}")


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a random PDP scenario and send it to cuOpt.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="cuOpt server base URL (default: %(default)s)")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="Path to the REST endpoint (default: %(default)s)")
    parser.add_argument("--depots", type=int, default=3, help="Number of depots to generate.")
    parser.add_argument("--stores", type=int, default=10, help="Number of store delivery points to generate.")
    parser.add_argument("--max-demand", type=int, default=20, help="Maximum demand per store (units).")
    parser.add_argument(
        "--coordinate-scale",
        type=float,
        default=100.0,
        help="Upper bound for random coordinates (0..scale).",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility.")
    parser.add_argument(
        "--vehicle-count",
        type=int,
        default=0,
        help="Total vehicles to generate (default: depots + stores).",
    )
    parser.add_argument("--time-limit", type=int, default=60, help="Solver time limit in seconds.")
    parser.add_argument("--export", help="Write scenario + solution JSON to this path once complete.")
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=1.0,
        help="Seconds to wait between status checks.",
    )
    parser.add_argument(
        "--poll-timeout",
        type=float,
        default=60.0,
        help="Maximum seconds to wait for a completed solution before giving up.",
    )
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Request timeout in seconds.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    client = CuOptClient(base_url=args.base_url, timeout=args.timeout)
    run_log: Dict[str, Any] = {
        "summary": {},
        "status_log": [],
    }
    payload, metadata, run_log = generate_and_summarize_scenario(args, run_log)
    return handle_response(client, payload, metadata, run_log, args)

def handle_response(client, payload, metadata, run_log, args):
    try:
        response = client.post(args.endpoint, payload)
    except requests.RequestException as exc:
        print(f"Request failed: {exc}")
        run_log["status"] = "request_failed"
        run_log["request_error"] = str(exc)
        _write_run_log(run_log)
        return 1

    try:
        response_data = response.json()
    except ValueError:
        try:
            response_data = {"raw_text": response.text}
        except Exception:
            response_data = {"raw_text": None}

    run_log["request_response"] = response_data
    status_entry_request = {
        "stage": "request",
        "http_status": int(response.status_code),
        "ok": bool(response.ok),
    }
    run_log["status_log"].append(status_entry_request)

    if not response.ok:
        run_log["status"] = "request_failed"
        _write_run_log(run_log)
        return 1

    request_id = None
    if isinstance(response_data, Mapping):
        request_id = response_data.get("reqId") or response_data.get("request_id")

    if not request_id:
        print("No request ID found in response; skipping solution fetch.")
        run_log["status"] = "no_request_id"
        _write_run_log(run_log)
        return 0

    run_log["request_id"] = request_id

    print("Scenario generated; waiting for solution...")
    solution_response = wait_for_solution(
        client,
        request_id,
        poll_interval=args.poll_interval,
        timeout=args.poll_timeout,
    )


    if not solution_response:
        run_log["status"] = "timeout"
        _write_run_log(run_log)
        return 1

    status_entry = {
        "stage": "solution",
        "http_status": int(solution_response.status_code),
        "ok": bool(solution_response.ok),
    }
    run_log["status_log"].append(status_entry)

    solution_data = _capture_response(solution_response, run_log)
    if solution_response.ok:
        run_log["status"] = "completed"
    else:
        run_log["status"] = "error"

    if args.export and isinstance(solution_data, Mapping):
        export_path = Path(args.export)
        export_scenario(export_path, payload, metadata, solution_data)
        print(f"Export complete: {export_path.resolve()}")
        run_log["export_path"] = str(export_path.resolve())

    _write_run_log(run_log)
    return 0 if solution_response.ok else 1

def generate_and_summarize_scenario(args, run_log):
    num_depots = max(1, args.depots)
    num_stores = max(1, args.stores)
    max_demand = max(1, args.max_demand)
    coordinate_scale = max(1.0, args.coordinate_scale)

    requested_vehicle_count = int(args.vehicle_count)
    if requested_vehicle_count <= 0:
        total_vehicle_count = num_depots + num_stores
    else:
        total_vehicle_count = max(requested_vehicle_count, num_depots)

    payload, metadata = build_random_payload(
        num_depots=num_depots,
        num_stores=num_stores,
        max_demand=max_demand,
        coordinate_scale=coordinate_scale,
        total_vehicle_count=total_vehicle_count,
        seed=args.seed,
    )

    payload.setdefault("solver_config", {})["time_limit"] = args.time_limit

    global CONSOLE_DEPOT_SET, CONSOLE_TASK_LABELS, CONSOLE_TASK_INFO
    depot_nodes: Set[int] = set()
    for loc in payload.get("fleet_data", {}).get("vehicle_locations", []):
        if isinstance(loc, Sequence) and loc:
            try:
                depot_nodes.add(int(loc[0]))
            except (ValueError, TypeError):
                continue
    CONSOLE_DEPOT_SET = depot_nodes

    task_info_meta = metadata.get("task_info")
    task_labels: Dict[int, str] = {}
    task_info_dict: Dict[int, Dict[str, Any]] = {}
    if isinstance(task_info_meta, Mapping):
        for key, info in task_info_meta.items():
            try:
                task_index = int(key)
            except (TypeError, ValueError):
                continue
            if not isinstance(info, Mapping):
                continue
            info_copy: Dict[str, Any] = dict(info)
            task_info_dict[task_index] = info_copy
            task_type = str(info_copy.get("type", "")).lower()
            depot_node = info_copy.get("depot_node")
            store_node = info_copy.get("store_node")
            store_index = info_copy.get("store_index")
            demand_value = info_copy.get("demand")
            store_label = None
            if store_index is not None:
                try:
                    store_label = f"store {int(store_index) + 1}"
                except Exception:
                    store_label = f"store {store_index}"
            if not store_label:
                store_label = f"node {store_node}"
            if task_type == "pickup":
                label = f"Depot {depot_node} pickup {store_label} (demand {demand_value})"
            elif task_type == "drop":
                label = f"Store {store_node} delivery {store_label} (demand {demand_value})"
            else:
                label = None
            if label:
                task_labels[task_index] = label
    CONSOLE_TASK_INFO = task_info_dict
    CONSOLE_TASK_LABELS = task_labels

    print(f"POST {args.base_url.rstrip('/')}{args.endpoint}")
    payload_path = Path(f"cuopt_payload_{int(time.time())}.json").resolve()

    run_log["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    run_log["payload_path"] = str(payload_path)

    try:
        payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception as exc:
        run_log["payload_write_error"] = str(exc)

    print("Scenario generated; details will be written to the run log.")

    print("\nScenario summary:")
    total_vehicles = len(payload["fleet_data"]["vehicle_ids"])
    print(f"  Depots: {num_depots}, Stores: {num_stores}, Seed: {args.seed}, Vehicles: {total_vehicles}")
    depot_stock = metadata.get("depot_stock", {})
    if depot_stock:
        print("  Depot starting stock:")
        for depot_node in sorted(depot_stock):
            print(f"    Depot node {depot_node}: {depot_stock[depot_node]} units")
    print("  Store demand assignments (store_node -> depot_node, demand):")
    summary_assignments: List[Dict[str, Any]] = []
    store_nodes = sorted(metadata["assignments"].keys())
    for node in store_nodes:
        store_index = node - num_depots
        depot = metadata["assignments"][node]
        demand = metadata["store_demands"][store_index]
        print(f"    Store node {node} (demand {demand}) <= Depot node {depot}")
        summary_assignments.append({"store_node": int(node), "store_index": int(store_index), "depot_node": int(depot), "demand": int(demand)})
    stock_events = metadata.get("depot_stock_events") or []
    if stock_events:
        print("  Stock depletion timeline:")
        for event in stock_events:
            depot_node = event.get("depot_node")
            store_node = event.get("store_node")
            store_index = event.get("store_index")
            demand = event.get("demand")
            remaining = event.get("remaining_stock")
            store_suffix = f" (store {store_index})" if store_index is not None else ""
            print(
                f"    Depot node {depot_node} -> Store node {store_node}{store_suffix} picks {demand}; remaining stock {remaining}"
            )
    run_log["summary"] = {
        "store_count": num_stores,
        "depot_count": num_depots,
        "depots": num_depots,
        "stores": num_stores,
        "seed": args.seed,
        "vehicles": total_vehicles,
        "depot_stock": depot_stock,
        "depot_stock_remaining": metadata.get("depot_stock_remaining"),
        "assignments": summary_assignments,
        "stock_events": stock_events,
    }
    return payload, metadata, run_log


if __name__ == "__main__":
    raise SystemExit(main())
