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
) -> Dict[int, int]:
    assignments: Dict[int, int] = {}
    for store in store_indices:
        best_depot = min(
            depot_indices,
            key=lambda depot: distance_matrix[depot][store],
        )
        assignments[store] = best_depot
    return assignments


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

    depot_coords: List[Tuple[float, float]] = []
    for _ in range(num_depots):
        depot_coords.append((0.0, 0.0))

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
    assignments = assign_stores_to_depots(distance_matrix, depot_indices, store_indices)

    task_locations: List[int] = []
    task_ids: List[str] = []
    demands: List[int] = []
    pickup_delivery_pairs: List[List[int]] = []
    service_times: List[int] = []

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

        drop_index = len(task_locations)
        task_locations.append(store_node)
        task_ids.append(f"Drop-{store_offset}")
        demands.append(-demand_value)
        service_times.append(0)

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
        status_response = client.get(f"/cuopt/request/{request_id}")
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
    formatted: List[str] = []
    previous_label: str | None = None
    for node in stops:
        label = _format_stop_label(node)
        if label is None:
            label = f"Stop {node}"
        if label == previous_label:
            continue
        formatted.append(label)
        previous_label = label
    if not formatted:
        return ["(empty route)"]
    return formatted


def _format_stop_label(node_index: int) -> str | None:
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
        "payload": payload,
        "routes": routes_export,
        "solver": {
            "status": solver_response.get("status"),
            "cost": solver_response.get("solution_cost"),
            "objective_values": solver_response.get("objective_values"),
            "warnings": solution.get("warnings", []),
        },
        "task_demands": task_demands,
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

    global CONSOLE_DEPOT_SET
    depot_nodes: Set[int] = set()
    for loc in payload.get("fleet_data", {}).get("vehicle_locations", []):
        if isinstance(loc, Sequence) and loc:
            try:
                depot_nodes.add(int(loc[0]))
            except (ValueError, TypeError):
                continue
    CONSOLE_DEPOT_SET = depot_nodes

    print(f"POST {args.base_url.rstrip('/')}{args.endpoint}")
    print("Payload:")
    print(json.dumps(payload, indent=2))

    print("\nScenario summary:")
    total_vehicles = len(payload["fleet_data"]["vehicle_ids"])
    print(f"  Depots: {num_depots}, Stores: {num_stores}, Seed: {args.seed}, Vehicles: {total_vehicles}")
    print("  Store demand assignments (store_node -> depot_node, demand):")
    store_nodes = sorted(metadata["assignments"].keys())
    for node in store_nodes:
        store_index = node - num_depots
        depot = metadata["assignments"][node]
        demand = metadata["store_demands"][store_index]
        print(f"    Store node {node} (demand {demand}) <= Depot node {depot}")

    try:
        response = client.post(args.endpoint, payload)
    except requests.RequestException as exc:
        print(f"Request failed: {exc}")
        return 1

    response_data = print_response(response)
    if not response.ok:
        return 1

    request_id = None
    if isinstance(response_data, Mapping):
        request_id = response_data.get("reqId") or response_data.get("request_id")

    if not request_id:
        print("No request ID found in response; skipping solution fetch.")
        return 0

    solution_response = wait_for_solution(
        client,
        request_id,
        poll_interval=args.poll_interval,
        timeout=args.poll_timeout,
    )

    if not solution_response:
        return 1

    print("\nSolution:")
    solution_data = print_response(solution_response)
    if args.export and isinstance(solution_data, Mapping):
        export_scenario(Path(args.export), payload, metadata, solution_data)
    return 0 if solution_response.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
