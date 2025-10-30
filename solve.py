import os
import pandas as pd
import numpy as np
from math import radians, sin, cos, sqrt, atan2
import cudf
from cuopt import routing
from dotenv import load_dotenv
import xpress as xp


# ============================================================
# 0️⃣ Load environment and initialize Xpress
# ============================================================

load_dotenv()
license_path = os.getenv("XPRESS_LICENSE")

if license_path and os.path.exists(os.path.expanduser(license_path)):
    xp.init(os.path.expanduser(license_path))
    print(f"✅ Xpress license loaded from {os.path.expanduser(license_path)}")
else:
    print("⚠️ Using Xpress Community License (no XPRESS_LICENSE found)")


# ============================================================
# 1️⃣ Haversine Utility
# ============================================================

def haversine(lat1, lon1, lat2, lon2):
    R = 6371
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat/2)**2 + cos(radians(lat1))*cos(radians(lat2))*sin(dlon/2)**2
    return R * 2 * atan2(sqrt(a), sqrt(1 - a))


def build_distance_matrix(loc_df):
    coords = loc_df[['latitude', 'longitude']].to_numpy()
    n = len(coords)
    dist = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            if i != j:
                dist[i, j] = haversine(*coords[i], *coords[j])
    return dist


# ============================================================
# 2️⃣ Facility Assignment with Xpress
# ============================================================

def solve_facility_assignment(loc_df, orders_df, distance_matrix):
    depots = loc_df[loc_df['type'] == 'depot']

    # Create location_id to matrix index mapping
    loc_id_to_idx = {loc_id: idx for idx, loc_id in enumerate(loc_df['location_id'])}

    m = xp.problem(name="facility_assignment")

    # Variables: assign each ORDER to a facility
    x = {(i, j): m.addVariable(name=f"x_{i}_{j}", vartype=xp.binary)
         for i in depots['location_id'] for j in orders_df['order_id']}

    # Objective: minimize distance from depot to pickup location
    m.setObjective(
        xp.Sum(distance_matrix[loc_id_to_idx[i], loc_id_to_idx[orders_df.loc[orders_df['order_id'] == j, 'pickup_id'].iloc[0]]] * x[i, j]
               for i in depots['location_id'] for j in orders_df['order_id']),
        sense=xp.minimize
    )

    # Each order → 1 depot
    for j in orders_df['order_id']:
        m.addConstraint(xp.Sum(x[i, j] for i in depots['location_id']) == 1)

    m.solve()

    assignments = [
        {"order_id": j, "assigned_facility_id": i}
        for i in depots['location_id']
        for j in orders_df['order_id']
        if m.getSolution(x[i, j]) > 0.5
    ]

    df = pd.DataFrame(assignments)
    df.to_csv("facility_assignment.csv", index=False)
    print("✅ FICO facility assignment saved to facility_assignment.csv")
    return df


# ============================================================
# 3️⃣ cuOpt Routing Helper Functions
# ============================================================

def build_cost_matrix(loc_df, avg_speed_kmh=40):
    coords = loc_df[['latitude', 'longitude']].to_numpy()
    n = len(coords)
    dist_matrix = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            if i != j:
                dist_matrix[i, j] = haversine(*coords[i], *coords[j])
    time_matrix = (dist_matrix / avg_speed_kmh) * 60  # min
    return dist_matrix, time_matrix


def clean_order_data(orders_df):
    """Ensure all numeric fields are valid for cuOpt."""
    numeric_cols = [
        "pickup_id", "delivery_id", "demand",
        "earliest_pickup", "latest_pickup",
        "earliest_delivery", "latest_delivery",
        "pickup_service_time", "delivery_service_time"
    ]
    for col in numeric_cols:
        if col not in orders_df:
            if "id" in col:
                orders_df[col] = np.arange(len(orders_df))
            else:
                orders_df[col] = 1
        orders_df[col] = pd.to_numeric(orders_df[col], errors="coerce").fillna(1)
    return orders_df


# ============================================================
# 4️⃣ cuOpt Solver (Unified - All Facilities)
# ============================================================

def solve_all_facilities_unified(loc_df, orders_df, robots_df, assign_df):
    """Solve all facilities at once in a single cuOpt model."""

    print("\n🚀 Building unified cuOpt model for all facilities...")

    # Clean order data
    orders_df = clean_order_data(orders_df.copy())

    # Ensure numeric demand
    if "demand" not in orders_df.columns:
        orders_df["demand"] = 1
    orders_df["demand"] = pd.to_numeric(orders_df["demand"], errors="coerce").fillna(1).astype(int)

    # Merge assignment info into orders
    orders_with_facility = orders_df.merge(assign_df, on="order_id")

    # Map location IDs to matrix indices (0-based)
    loc_id_to_idx = {loc_id: idx for idx, loc_id in enumerate(loc_df["location_id"])}
    orders_with_facility["pickup_idx"] = orders_with_facility["pickup_id"].map(loc_id_to_idx)
    orders_with_facility["delivery_idx"] = orders_with_facility["delivery_id"].map(loc_id_to_idx)

    # Build cost/time matrices
    cost_matrix, time_matrix = build_cost_matrix(loc_df)
    n_locations = len(cost_matrix)

    # Convert to cuDF
    cost_matrix = cudf.DataFrame(cost_matrix)
    time_matrix = cudf.DataFrame(time_matrix)
    transport_order_data = cudf.DataFrame(orders_with_facility)
    robot_data = cudf.DataFrame(robots_df).set_index("robot_id")

    # Get facility assignments
    facilities = assign_df["assigned_facility_id"].unique()
    n_facilities = len(facilities)

    # Distribute vehicles across facilities
    n_total_vehicles = len(robot_data)
    vehicles_per_facility = max(1, n_total_vehicles // n_facilities)

    # Assign vehicles to depot locations
    vehicle_start_locs = []
    vehicle_end_locs = []

    for i, fac_id in enumerate(sorted(facilities)):
        depot_idx = loc_id_to_idx[fac_id]
        n_veh = vehicles_per_facility
        # Give remaining vehicles to last facility
        if i == len(facilities) - 1:
            n_veh = n_total_vehicles - len(vehicle_start_locs)

        for _ in range(n_veh):
            vehicle_start_locs.append(depot_idx)
            vehicle_end_locs.append(depot_idx)

    vehicle_start_locs = cudf.Series(vehicle_start_locs, dtype='int32')
    vehicle_end_locs = cudf.Series(vehicle_end_locs, dtype='int32')

    n_vehicles = len(vehicle_start_locs)
    n_orders = len(transport_order_data) * 2

    print(f"  📊 Locations: {n_locations}, Vehicles: {n_vehicles}, Orders: {len(transport_order_data)}")
    print(f"  🏭 Facilities: {n_facilities}, Vehicles per facility: ~{vehicles_per_facility}")

    # Build DataModel
    data_model = routing.DataModel(n_locations, n_vehicles, n_orders)
    data_model.add_cost_matrix(cost_matrix)
    data_model.add_transit_time_matrix(time_matrix)

    # Set vehicle locations (each vehicle at its assigned depot)
    data_model.set_vehicle_locations(vehicle_start_locs, vehicle_end_locs)

    # Demand dimension
    raw_demand = transport_order_data["demand"].astype("int32")
    drop_off_demand = raw_demand * -1
    order_demand = cudf.concat([raw_demand, drop_off_demand], ignore_index=True)

    # Use only available vehicles' capacities
    vehicle_capacities = robot_data["capacity"].astype("int32").head(n_vehicles)
    data_model.add_capacity_dimension("demand", order_demand, vehicle_capacities)

    # Pickup/delivery pairing
    pickup_locations = transport_order_data["pickup_idx"]
    delivery_locations = transport_order_data["delivery_idx"]
    order_locations = cudf.concat([pickup_locations, delivery_locations], ignore_index=True)
    data_model.set_order_locations(order_locations.astype("int32"))

    npairs = len(transport_order_data)
    pickup_orders = cudf.Series(range(npairs))
    delivery_orders = cudf.Series(range(npairs, 2 * npairs))
    data_model.set_pickup_delivery_pairs(pickup_orders, delivery_orders)

    # Time windows
    vehicle_earliest = cudf.Series(robot_data["start_time"].head(n_vehicles))
    vehicle_latest = cudf.Series(robot_data["end_time"].head(n_vehicles))
    order_earliest = cudf.concat([
        transport_order_data["earliest_pickup"],
        transport_order_data["earliest_delivery"]
    ], ignore_index=True)
    order_latest = cudf.concat([
        transport_order_data["latest_pickup"],
        transport_order_data["latest_delivery"]
    ], ignore_index=True)

    data_model.set_vehicle_time_windows(vehicle_earliest, vehicle_latest)
    data_model.set_order_time_windows(order_earliest, order_latest)

    order_service_time = cudf.concat([
        transport_order_data["pickup_service_time"],
        transport_order_data["delivery_service_time"]
    ], ignore_index=True)
    data_model.set_order_service_times(order_service_time)

    # Solve
    print("\n⏱️  Solving unified model...")
    solver_settings = routing.SolverSettings()
    solver_settings.set_time_limit(30)  # Longer time for unified solve
    solver_settings.set_verbose_mode(True)
    routing_solution = routing.Solve(data_model, solver_settings)

    if routing_solution.get_status() == 0:
        print("\n✅ cuOpt found a unified solution!")
        print("Total cost:", routing_solution.get_total_objective())
        print("Vehicles used:", routing_solution.get_vehicle_count())

        # Print each vehicle's route separately
        route_df = routing_solution.route.to_pandas()
        for vehicle_id in sorted(route_df['truck_id'].unique()):
            vehicle_route = route_df[route_df['truck_id'] == vehicle_id]

            # Find which facility this vehicle belongs to
            depot_loc = int(vehicle_route.iloc[0]['location'])
            depot_id = loc_df.iloc[depot_loc]['location_id']

            print(f"\n🚚 Vehicle {vehicle_id} (Facility {depot_id}) Route:")
            print("─" * 70)
            for idx, row in vehicle_route.iterrows():
                location = int(row['location'])
                route_order = int(row['route'])
                arrival = row['arrival_stamp']
                route_type = row['type']

                if route_type == 'Depot':
                    if idx == vehicle_route.index[0]:
                        print(f"  Start: Location {location} (Depot {depot_id}) at time {arrival:.1f}")
                    else:
                        print(f"  End:   Location {location} (Depot {depot_id}) at time {arrival:.1f}")
                elif route_type == 'Pickup':
                    print(f"  →  Pickup order {route_order} at Location {location} (arrival: {arrival:.1f})")
                elif route_type == 'Delivery':
                    print(f"  ←  Deliver order {route_order} at Location {location} (arrival: {arrival:.1f})")

            total_time = vehicle_route['arrival_stamp'].iloc[-1]
            print(f"  Total time: {total_time:.1f} minutes")

        print("\n" + "="*70)
    else:
        print(f"\n❌ cuOpt failed: status {routing_solution.get_status()}")
        print(f"Debug info:")
        print(f"  - n_locations: {n_locations}")
        print(f"  - n_vehicles: {n_vehicles}")
        print(f"  - n_orders: {n_orders}")


# ============================================================
# 4️⃣ cuOpt Solver (Per-Facility - DEPRECATED)
# ============================================================

def solve_with_cuopt(locations_path, orders_path, robots_path):
    loc_df = pd.read_csv(locations_path)
    orders_df = clean_order_data(pd.read_csv(orders_path))
    robots_df = pd.read_csv(robots_path)

    # Ensure numeric demand
    if "demand" not in orders_df.columns:
        orders_df["demand"] = 1
    orders_df["demand"] = pd.to_numeric(orders_df["demand"], errors="coerce").fillna(1).astype(int)

    # Distance/time (location_id already mapped to 0-based indices from pipeline)
    cost_matrix, time_matrix = build_cost_matrix(loc_df)
    n_locations = len(cost_matrix)

    cost_matrix = cudf.DataFrame(cost_matrix)
    time_matrix = cudf.DataFrame(time_matrix)
    transport_order_data = cudf.DataFrame(orders_df)
    robot_data = cudf.DataFrame(robots_df).set_index("robot_id")

    n_vehicles = len(robot_data)
    n_orders = len(transport_order_data) * 2

    data_model = routing.DataModel(n_locations, n_vehicles, n_orders)
    data_model.add_cost_matrix(cost_matrix)
    data_model.add_transit_time_matrix(time_matrix)

    # Set all vehicles to start and end at depot (location 0)
    vehicle_locations = cudf.Series([0] * n_vehicles, dtype='int32')
    data_model.set_vehicle_locations(vehicle_locations, vehicle_locations)

    # Demand dimension
    raw_demand = transport_order_data["demand"].astype("int32")
    drop_off_demand = raw_demand * -1
    order_demand = cudf.concat([raw_demand, drop_off_demand], ignore_index=True)
    data_model.add_capacity_dimension("demand", order_demand, robot_data["capacity"].astype("int32"))

    # Pickup/delivery pairing
    pickup_locations = transport_order_data["pickup_id"]
    delivery_locations = transport_order_data["delivery_id"]
    order_locations = cudf.concat([pickup_locations, delivery_locations], ignore_index=True)
    data_model.set_order_locations(order_locations.astype("int32"))

    npairs = len(transport_order_data)
    pickup_orders = cudf.Series(range(npairs))
    delivery_orders = cudf.Series(range(npairs, 2 * npairs))
    data_model.set_pickup_delivery_pairs(pickup_orders, delivery_orders)

    # Time windows
    vehicle_earliest = cudf.Series(robot_data["start_time"])
    vehicle_latest = cudf.Series(robot_data["end_time"])
    order_earliest = cudf.concat([
        transport_order_data["earliest_pickup"],
        transport_order_data["earliest_delivery"]
    ], ignore_index=True)
    order_latest = cudf.concat([
        transport_order_data["latest_pickup"],
        transport_order_data["latest_delivery"]
    ], ignore_index=True)

    data_model.set_vehicle_time_windows(vehicle_earliest, vehicle_latest)
    data_model.set_order_time_windows(order_earliest, order_latest)

    order_service_time = cudf.concat([
        transport_order_data["pickup_service_time"],
        transport_order_data["delivery_service_time"]
    ], ignore_index=True)
    data_model.set_order_service_times(order_service_time)

    # Solve
    solver_settings = routing.SolverSettings()
    solver_settings.set_time_limit(10)
    solver_settings.set_verbose_mode(True)
    routing_solution = routing.Solve(data_model, solver_settings)

    if routing_solution.get_status() == 0:
        print("\n✅ cuOpt found a solution!")
        print("Total cost:", routing_solution.get_total_objective())
        print("Vehicles used:", routing_solution.get_vehicle_count())

        # Print each vehicle's route separately
        route_df = routing_solution.route.to_pandas()
        for vehicle_id in sorted(route_df['truck_id'].unique()):
            vehicle_route = route_df[route_df['truck_id'] == vehicle_id]
            print(f"\n🚚 Vehicle {vehicle_id} Route:")
            print("─" * 70)
            for idx, row in vehicle_route.iterrows():
                location = int(row['location'])
                route_order = int(row['route'])
                arrival = row['arrival_stamp']
                route_type = row['type']

                if route_type == 'Depot':
                    if idx == vehicle_route.index[0]:
                        print(f"  Start: Location {location} (Depot) at time {arrival:.1f}")
                    else:
                        print(f"  End:   Location {location} (Depot) at time {arrival:.1f}")
                elif route_type == 'Pickup':
                    print(f"  →  Pickup order {route_order} at Location {location} (arrival: {arrival:.1f})")
                elif route_type == 'Delivery':
                    print(f"  ←  Deliver order {route_order} at Location {location} (arrival: {arrival:.1f})")

            total_time = vehicle_route['arrival_stamp'].iloc[-1]
            print(f"  Total time: {total_time:.1f} minutes")

        print("\n" + "="*70)
    else:
        print(f"\n❌ cuOpt failed: status {routing_solution.get_status()}")
        print(f"Debug info:")
        print(f"  - n_locations: {n_locations}")
        print(f"  - n_vehicles: {n_vehicles}")
        print(f"  - n_orders: {n_orders}")
        print(f"  - Order locations range: {order_locations.min()}-{order_locations.max()}")
        print(f"  - Vehicle capacities: {robot_data['capacity'].to_arrow().to_pylist()}")
        print(f"  - Order demands: {order_demand.to_arrow().to_pylist()}")
        print(f"  - Pickup/delivery pairs: {len(pickup_orders)}")
        print(f"  - Order earliest times: {order_earliest.to_arrow().to_pylist()}")
        print(f"  - Order latest times: {order_latest.to_arrow().to_pylist()}")


# ============================================================
# 5️⃣ Full Pipeline
# ============================================================

def run_pipeline(locations_path, orders_path, robots_path):
    loc_df = pd.read_csv(locations_path)
    orders_df = pd.read_csv(orders_path)
    robots_df = pd.read_csv(robots_path)

    print("\n🚀 Starting full pipeline...")
    dist_mat = build_distance_matrix(loc_df)

    assign_df = solve_facility_assignment(loc_df, orders_df, dist_mat)

    # Solve all facilities at once with unified model
    solve_all_facilities_unified(loc_df, orders_df, robots_df, assign_df)


# ============================================================
# 6️⃣ Run
# ============================================================

if __name__ == "__main__":
    run_pipeline(
        "data/locations.csv",
        "data/orders.csv",
        "data/robots.csv"
    )

