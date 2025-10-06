# cuOpt Scenario Toolkit

## Overview
This repository packages two cooperating tools:
- `cuopt.py` generates randomized pickup-and-delivery (PDP) scenarios, submits them to an NVIDIA cuOpt REST service, and prints the resulting routes. Optionally, it exports the full scenario plus solver response for later review.
- The `web/` folder hosts a Three.js viewer that renders exported scenarios in 3D so you can inspect depot, store, and vehicle activity interactively.

Follow the steps below to prepare your Python environment, run cuOpt jobs, export the results, and launch the viewer.

## Repository Layout
- `cuopt.py` - CLI utility for scenario generation and cuOpt submission.
- `web/` - Static assets (HTML, JavaScript, CSS, and libraries) for the 3D route viewer.
- `web/scenario.json` - Default scenario payload consumed by the viewer; regenerated via `cuopt.py --export`.
- `package.json` - Declares optional npm dependencies if you prefer managing Three.js through Node.js tooling.

## Prerequisites
- Python 3.9+ with `pip`.
- Access to a running cuOpt REST server (default URL `http://localhost:8000`).
- (Optional) Node.js 18+ if you plan to use npm-based static servers instead of Python's built-in server.

## 1. Create and Activate a Python Environment
Install dependencies into an isolated virtual environment to avoid conflicts.

```powershell
# From the repository root (C:\Users\phili\Cuopt)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install requests msgpack
```

```bash
# macOS/Linux alternative
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install requests msgpack
```

> `msgpack` is optional; install it to decode cuOpt msgpack responses automatically.

## 2. Configure cuOpt Endpoint (Optional)
If your cuOpt service is not hosted on `http://localhost:8000`, set the `CUOPT_BASE_URL` environment variable so `cuopt.py` picks it up automatically.

```powershell
# Example: point to a remote cuOpt instance
$env:CUOPT_BASE_URL = "http://cuopt.example.com:8000"
```

```bash
# macOS/Linux
export CUOPT_BASE_URL="http://cuopt.example.com:8000"
```

You can also override the endpoint per run via `--base-url` and `--endpoint` flags.

## 3. Run cuopt.py and Submit a Scenario
Invoke `cuopt.py` after activating your virtual environment. Adjust the arguments as needed for your scenario size and solver budget.

```powershell
python cuopt.py --depots 3 --stores 12 --time-limit 90
```

Key flags:
- `--depots`, `--stores`: counts for generated nodes (minimum 1 each).
- `--vehicle-count`: total fleet size (defaults to `depots + stores`).
- `--max-demand`, `--coordinate-scale`, `--seed`: govern demand and coordinate randomness.
- `--time-limit`: cuOpt solve time in seconds.
- `--poll-timeout`: maximum seconds to wait while polling for completion (default 60).
- `--export <path>`: write a combined scenario + solution file for the viewer.

The script prints the POSTed payload, solver response, and extracts vehicle routes for quick inspection. If the cuOpt server returns a request identifier, `cuopt.py` polls until the solution is ready.

## 4. Export a Scenario for the Viewer
Generate a fresh export that the Three.js UI can render. The viewer looks for `web/scenario.json` by default.

```powershell
python cuopt.py --depots 4 --stores 18 --time-limit 120 --export web/scenario.json
```

You can keep historical exports by writing to unique filenames (for example, `web/exports/run-001.json`) and loading them via `?data=` query parameters in the viewer URL.

## 5. Launch the Web Viewer
The viewer is a static site; any local HTTP server works. Start one from the `web/` directory, then open the reported URL in your browser.

```powershell
# In a second terminal while cuopt.py remains activated if desired
cd web
python -m http.server 5173
```

```bash
# macOS/Linux
cd web
python3 -m http.server 5173
```

Visit `http://localhost:5173/` in your browser. The viewer loads `scenario.json` automatically and renders depots, stores, and routes. Use the GUI (top-right) to animate vehicle movement and adjust playback.

### Optional: Serve with Node.js
a. Install dependencies (one-time):
```powershell
npm install
```
b. Start a static server:
```powershell
npx http-server web --port 5173 --cors
```
Open `http://localhost:5173/` once the server is running. The bundled `three.min.js`, `OrbitControls.js`, and `lil-gui.umd.min.js` files are loaded locally; no CDN required.

## 6. Regenerating and Viewing New Data
1. Run `cuopt.py --export web/scenario.json` with your desired parameters.
2. Refresh the browser tab hosting `http://localhost:5173/` to see the updated visualization.

Because the `fetch` call disables caching, you always receive the latest export without clearing the browser cache.

## Troubleshooting
- **`cuopt.py` connection errors**: Confirm the cuOpt REST server is reachable and that firewalls allow outbound calls from your machine. Override the base URL with `--base-url` if necessary.
- **Requests stay queued**: Increase `--poll-timeout` or check the cuOpt deployment for backlog before resubmitting.
- **HTTP 4xx/5xx responses**: Inspect the printed payload and solver response for validation errors. Adjust scenario parameters (for example, reduce `--stores` or extend `--time-limit`).
- **Viewer shows "Three.js failed to load"**: Ensure the bundled libraries remain next to `index.html`, or allow the fallback CDN URLs to load.
- **Stale visualization**: Verify that the static server process is still running and that the export command wrote to `web/scenario.json` without errors.

## Next Steps
- Automate repetitive runs by scripting different parameter sets for `cuopt.py`.
- Extend the viewer by placing additional exported files into `web/` and loading them with `?data=filename.json`.
