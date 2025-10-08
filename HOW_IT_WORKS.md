# How the cuOpt Scenario Toolkit Works

This document provides a technical overview of the cuOpt Scenario Toolkit, explaining the architecture, data flow, and key components of the project.

## Project Architecture

The project consists of three main components:

1.  **Scenario Generator and Solver (`cuopt.py`):** A Python script responsible for creating random pickup-and-delivery problems, sending them to a cuOpt server for optimization, and processing the results.
2.  **cuOpt REST Server:** An external service (expected to be running separately) that receives optimization problems, solves them using NVIDIA's cuOpt engine, and returns the optimized vehicle routes.
3.  **3D Route Viewer (`web/` directory):** A static web application that visualizes the scenarios and their solutions in a 3D environment using Three.js.

## Data Flow

The data flows through the system as follows:

1.  **Scenario Generation:** The user runs `cuopt.py`, specifying parameters like the number of depots and stores. The script generates a random scenario, including node coordinates, demands, and vehicle capacities.
2.  **Optimization Request:** `cuopt.py` constructs a JSON payload describing the scenario and sends it to the cuOpt REST server's `/cuopt/request` endpoint.
3.  **Polling for Solution:** The cuOpt server returns a request ID. `cuopt.py` then polls the `/cuopt/request/{request_id}` endpoint until the status is "completed".
4.  **Solution Retrieval:** Once the solution is ready, `cuopt.py` fetches it from the `/cuopt/solution/{request_id}` endpoint.
5.  **Exporting for Visualization:** The user can use the `--export` flag to save the complete scenario and solution data to a JSON file (e.g., `web/scenario.json`).
6.  **Visualization:** The web-based viewer, when opened, fetches the `scenario.json` file. It then uses Three.js to render the depots, stores, and vehicle routes described in the file. The viewer also provides an interactive timeline to animate the vehicle movements.

## Code Overview

### Backend (`cuopt.py`)

-   **`main()`:** The entry point of the script. It parses command-line arguments, generates a random payload, sends it to the cuOpt server, and handles the response.
-   **`build_random_payload()`:** This function is the core of the scenario generation. It creates random coordinates for depots and stores, assigns stores to depots, and defines tasks (pickups and deliveries) and vehicle properties.
-   **`CuOptClient`:** A simple class that wraps the `requests` library to handle communication with the cuOpt REST server.
-   **`wait_for_solution()`:** This function polls the cuOpt server to check the status of a request and retrieves the solution when it's ready.
-   **`export_scenario()`:** This function writes the scenario and solution data to a JSON file that can be used by the web viewer.

### Frontend (`web/app.js`)

-   **Initialization:** The script starts by fetching the `scenario.json` file.
-   **`initViewer()`:** This is the main function for setting up the 3D scene. It initializes the Three.js renderer, camera, controls, and lighting.
-   **Node Creation:** It reads the node data from the JSON file and creates 3D objects (cylinders for depots, boxes for stores) to represent them in the scene.
-   **Route Visualization:** It draws lines to represent the vehicle routes and creates sphere objects to represent the vehicles themselves.
-   **Animation Loop (`animate()`):** This function is called on every frame. It updates the positions of the vehicles based on the current time in the playback timeline, creating the animation effect.
-   **User Interface:** It uses the `lil-gui` library to create a simple GUI for controlling the playback (play/pause, speed, time).
