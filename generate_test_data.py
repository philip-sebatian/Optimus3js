import pandas as pd
import numpy as np
import os
import argparse
from random import randint, uniform, choice, seed

# ============================================================
# Utility: Random coordinate generator
# ============================================================
def random_coordinates(n, center_lat=37.7749, center_lon=-122.4194, spread_km=20):
    """Generate n random coordinates around a center point."""
    coords = []
    for _ in range(n):
        # Rough conversion: 1 degree ≈ 111 km
        dlat = uniform(-spread_km/111, spread_km/111)
        dlon = uniform(-spread_km/111, spread_km/111)
        coords.append((center_lat + dlat, center_lon + dlon))
    return coords

# ============================================================
# Main data generation
# ============================================================
def generate_data(output_dir, n_depots=3, n_orders=20, n_robots=5, seed_value=42):
    seed(seed_value)
    np.random.seed(seed_value)

    os.makedirs(output_dir, exist_ok=True)

    # ========================================================
    # 1️⃣ Locations
    # ========================================================
    depots = random_coordinates(n_depots, spread_km=5)
    customers = random_coordinates(n_orders * 2, spread_km=30)
    all_locations = depots + customers

    loc_df = pd.DataFrame(all_locations, columns=["latitude", "longitude"])
    loc_df["location_id"] = range(len(loc_df))
    loc_df["type"] = ["depot"] * n_depots + ["customer"] * (len(all_locations) - n_depots)
    loc_path = os.path.join(output_dir, "locations.csv")
    loc_df.to_csv(loc_path, index=False)

    # ========================================================
    # 2️⃣ Orders
    # ========================================================
    pickup_ids = np.random.randint(n_depots, len(all_locations), size=n_orders)
    delivery_ids = np.random.randint(n_depots, len(all_locations), size=n_orders)
    demand = np.random.randint(1, 3, size=n_orders)

    orders_df = pd.DataFrame({
        "order_id": range(n_orders),
        "pickup_id": pickup_ids,
        "delivery_id": delivery_ids,
        "demand": demand,
        "earliest_pickup": np.zeros(n_orders, dtype=int),
        "latest_pickup": np.random.randint(120, 300, size=n_orders),  # 2-5 hours for pickup
        "pickup_service_time": np.random.randint(5, 15, size=n_orders),
        "earliest_delivery": np.zeros(n_orders, dtype=int),
        "latest_delivery": np.random.randint(300, 600, size=n_orders),  # 5-10 hours for delivery
        "delivery_service_time": np.random.randint(5, 15, size=n_orders)
    })
    orders_path = os.path.join(output_dir, "orders.csv")
    orders_df.to_csv(orders_path, index=False)

    # ========================================================
    # 3️⃣ Robots
    # ========================================================
    robot_df = pd.DataFrame({
        "robot_id": range(n_robots),
        "capacity": np.random.randint(8, 15, size=n_robots),  # Higher capacity (8-14 instead of 3-5)
        "start_time": np.zeros(n_robots, dtype=int),
        "end_time": np.ones(n_robots, dtype=int) * 600  # 10 hours working time
    })
    robots_path = os.path.join(output_dir, "robots.csv")
    robot_df.to_csv(robots_path, index=False)

    print(f"\n✅ Data successfully generated in: {output_dir}")
    print(f" - {loc_path}")
    print(f" - {orders_path}")
    print(f" - {robots_path}")
    print(f"\nDepots: {n_depots}, Orders: {n_orders}, Robots: {n_robots}\n")

# ============================================================
# CLI
# ============================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate test data for cuOpt pipeline.")
    parser.add_argument("--output", type=str, default="data", help="Output directory for CSVs")
    parser.add_argument("--depots", type=int, default=3, help="Number of depots (facilities)")
    parser.add_argument("--orders", type=int, default=20, help="Number of pickup/delivery orders")
    parser.add_argument("--robots", type=int, default=5, help="Number of robots/vehicles")
    args = parser.parse_args()

    generate_data(args.output, args.depots, args.orders, args.robots)

