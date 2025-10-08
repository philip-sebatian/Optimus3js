(function () {
  if (typeof window.THREE === 'undefined') {
    showError('Three.js failed to load. Ensure three.min.js is accessible locally or via the CDN script tag.');
    return;
  }
  if (typeof window.THREE.OrbitControls === 'undefined') {
    showError('OrbitControls failed to load. Make sure OrbitControls.js is available alongside index.html, or update the script tag.');
    return;
  }
  if (!window.lil || !window.lil.GUI) {
    showError('lil-gui failed to load. Ensure lil-gui.umd.min.js is present or reachable.');
    return;
  }

  const params = new URLSearchParams(window.location.search);
  const dataUrl = params.get('data') || 'scenario.json';

  fetch(dataUrl, { cache: 'no-store' })
    .then((resp) => {
      if (!resp.ok) {
        throw new Error('Failed to load scenario JSON (' + resp.status + ')');
      }
      return resp.json();
    })
    .then(initViewer)
    .catch((err) => {
      console.error(err);
      showError(err.message);
    });
})();

function showError(message) {
  const overlay = document.getElementById('overlay');
  if (overlay) {
    overlay.innerHTML += '<p style="color:#f88">' + message + '</p>';
  } else {
    alert(message);
  }
}

function initViewer(data) {
  const container = document.getElementById('container');
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x08090f);

  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(window.devicePixelRatio || 1);
  renderer.setSize(container.clientWidth || window.innerWidth, container.clientHeight || window.innerHeight);
  container.appendChild(renderer.domElement);

  const camera = new THREE.PerspectiveCamera(45, (container.clientWidth || window.innerWidth) / (container.clientHeight || window.innerHeight), 0.1, 2000);

  const controls = new THREE.OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.05;
  controls.screenSpacePanning = false;
  controls.zoomSpeed = 1.0;
  controls.minDistance = 20;
  controls.maxDistance = 800;

  const ambient = new THREE.AmbientLight(0xffffff, 0.6);
  scene.add(ambient);
  const dirLight = new THREE.DirectionalLight(0xffffff, 0.6);
  dirLight.position.set(60, 120, 80);
  scene.add(dirLight);

  const depotSet = new Set((data.depot_indices || []).map(Number));
  const storeIndexList = (data.store_indices || []).map(Number);
  const storeDemandValues = Array.isArray(data.store_demands) ? data.store_demands : [];
  const storeDemandMap = new Map();
  for (let i = 0; i < storeIndexList.length; i += 1) {
    if (i < storeDemandValues.length) {
      storeDemandMap.set(storeIndexList[i], storeDemandValues[i]);
    }
  }

  const taskInfoRaw = data.task_info || {};
  const taskInfoByIndex = new Map();
  Object.keys(taskInfoRaw).forEach(function (key) {
    const numeric = Number(key);
    if (!Number.isFinite(numeric)) return;
    const info = taskInfoRaw[key] || {};
    taskInfoByIndex.set(numeric, info);
  });
  const payloadTaskIds = (((data.payload || {}).task_data || {}).task_ids) || [];
  const taskInfoById = new Map();
  payloadTaskIds.forEach(function (taskId, idx) {
    const info = taskInfoByIndex.get(idx);
    if (info) {
      const entry = Object.assign({ index: idx }, info);
      taskInfoById.set(String(taskId), entry);
    }
  });

  const depotVisuals = new Map();
  const metadataDepotEvents = Array.isArray(data.depot_stock_events) ? data.depot_stock_events : [];

  const nodeEntries = Object.entries(data.nodes || {}).map(function ([id, value]) {
    const node = value || {};
    const x = typeof node.x === 'number' ? node.x : node[0];
    const y = typeof node.y === 'number' ? node.y : node[1];
    let type = node.type;
    const numericId = Number(id);
    if (!type) {
      type = depotSet.has(numericId) ? 'depot' : 'store';
    }
    return { id: numericId, x: x || 0, y: y || 0, type: type };
  });

  if (!nodeEntries.length) {
    throw new Error('Scenario JSON is missing node coordinates.');
  }

  const bounds = nodeEntries.reduce(function (acc, node) {
    acc.minX = Math.min(acc.minX, node.x);
    acc.maxX = Math.max(acc.maxX, node.x);
    acc.minY = Math.min(acc.minY, node.y);
    acc.maxY = Math.max(acc.maxY, node.y);
    return acc;
  }, { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity });

  const rangeX = bounds.maxX - bounds.minX || 1;
  const rangeY = bounds.maxY - bounds.minY || 1;
  const extent = Math.max(rangeX, rangeY, 1);
  const nodeCount = Math.max(nodeEntries.length, 1);
  const targetSpan = 220 + Math.sqrt(nodeCount) * 40;
  const scale = targetSpan / extent;
  const centerX = (bounds.maxX + bounds.minX) / 2;
  const centerY = (bounds.maxY + bounds.minY) / 2;

  const nodeVectors = new Map();
  nodeEntries.forEach(function (node) {
    const position = new THREE.Vector3((node.x - centerX) * scale, 0, (node.y - centerY) * scale);
    nodeVectors.set(node.id, position);
  });

  const cameraHeight = Math.max(targetSpan * 0.35, 80);
  const cameraDistance = Math.max(targetSpan * 0.75, 150);
  camera.position.set(0, cameraHeight, cameraDistance);
  controls.target.set(0, 0, 0);
  controls.update();

  const gridSize = Math.ceil(targetSpan * 1.2 / 10) * 10;
  const gridDivisions = Math.max(30, Math.ceil(gridSize / 12));
  const grid = new THREE.GridHelper(gridSize, gridDivisions, 0x2a2a2a, 0x1a1a1a);
  grid.material.transparent = true;
  grid.material.opacity = 0.25;
  scene.add(grid);

  const depotGeometry = new THREE.CylinderGeometry(2.6, 2.6, 2.2, 24);
  const storeGeometry = new THREE.BoxGeometry(3.2, 3.2, 3.2);
  const depotMaterial = new THREE.MeshStandardMaterial({ color: 0xe53935, emissive: 0x240303, metalness: 0.1, roughness: 0.45 });
  const storeMaterial = new THREE.MeshStandardMaterial({ color: 0xffc53d, emissive: 0x2b1a00, metalness: 0.2, roughness: 0.35 });

  nodeEntries.forEach(function (node) {
    const material = node.type === 'depot' ? depotMaterial : storeMaterial;
    const geometry = node.type === 'depot' ? depotGeometry : storeGeometry;
    const mesh = new THREE.Mesh(geometry, material);
    const position = nodeVectors.get(node.id);
    mesh.position.copy(position);
    mesh.position.y += node.type === 'depot' ? 1.1 : 1.7;
    scene.add(mesh);

    if (node.type === 'depot') {
      const depotLabel = createLabel('Depot ' + node.id, '#fff');
      depotLabel.position.copy(position).add(new THREE.Vector3(0, 6, 0));
      scene.add(depotLabel);
      depotVisuals.set(node.id, { label: depotLabel, mesh: mesh });
    } else {
      const demand = storeDemandMap.has(node.id) ? storeDemandMap.get(node.id) : null;
      const labelText = demand != null ? 'Store ' + node.id + '\n(d=' + demand + ')' : 'Store ' + node.id;
      const storeLabel = createLabel(labelText, '#ffe082');
      storeLabel.position.copy(position).add(new THREE.Vector3(0, 5.5, 0));
      scene.add(storeLabel);
    }
  });

  const routes = data.routes || [];
  const colors = generateColorPalette(routes.length);

  const vehicles = [];
  const vehicleMap = new Map();
  let totalTime = 0;

  const demandLookup = buildDemandLookup(data);
  const capacityLookup = buildCapacityLookup(data);

  const depotStates = buildDepotStates(data, depotSet, storeIndexList, storeDemandMap, depotVisuals);

  routes.forEach(function (route, index) {
    const nodePath = (route.node_path || []).map(Number);
    if (nodePath.length === 0) return;
    const arrivals = (route.arrival_times || []).map(Number);
    if (arrivals.length === 0) {
      for (var i = 0; i < nodePath.length; i += 1) {
        arrivals[i] = i;
      }
    }

    const color = colors[index % colors.length];
    const linePositions = [];
    for (var j = 1; j < nodePath.length; j += 1) {
      const prev = nodePath[j - 1];
      const curr = nodePath[j];
      if (prev === curr) continue;
      const a = nodeVectors.get(prev);
      const b = nodeVectors.get(curr);
      if (!a || !b) continue;
      linePositions.push(a.clone());
      linePositions.push(b.clone());
    }

    if (linePositions.length) {
      const geometry = new THREE.BufferGeometry().setFromPoints(linePositions);
      const material = new THREE.LineBasicMaterial({ color: color, linewidth: 2 });
      const line = new THREE.LineSegments(geometry, material);
      scene.add(line);
    }

    const segments = [];
    let firstPosition = nodeVectors.get(nodePath[0]) ? nodeVectors.get(nodePath[0]).clone() : null;
    for (var k = 1; k < nodePath.length; k += 1) {
      const prevNode = nodePath[k - 1];
      const currNode = nodePath[k];
      const startTime = arrivals[Math.min(k - 1, arrivals.length - 1)] || k - 1;
      const endTime = arrivals[Math.min(k, arrivals.length - 1)] || k;
      if (prevNode === currNode || endTime <= startTime) continue;
      const start = nodeVectors.get(prevNode);
      const end = nodeVectors.get(currNode);
      if (!start || !end) continue;
      segments.push({
        startTime: startTime,
        endTime: endTime,
        startPos: start.clone(),
        endPos: end.clone(),
      });
      if (!firstPosition) firstPosition = start.clone();
      if (endTime > totalTime) totalTime = endTime;
    }

    const vehicleMesh = new THREE.Mesh(
      new THREE.SphereGeometry(2.4, 22, 22),
      new THREE.MeshStandardMaterial({ color: color, emissive: color & 0x202020, metalness: 0.15, roughness: 0.4 })
    );
    if (firstPosition) {
      vehicleMesh.position.copy(firstPosition);
    }
    vehicleMesh.position.y += 2.2;
    scene.add(vehicleMesh);

    const vehicleId = route.vehicle_id || 'Vehicle ' + (index + 1);
    const capacity = capacityLookup.get(vehicleId) || 0;
    const stockEvents = computeStockEvents(route, arrivals, demandLookup);
    recordDepotEventsForRoute(depotStates, route, arrivals, demandLookup, taskInfoById, depotSet);
    const initialStock = stockEvents.length ? stockEvents[0].stock : 0;

    const label = createLabel(formatVehicleLabel(initialStock, capacity), '#fff');
    label.position.copy(vehicleMesh.position).add(new THREE.Vector3(0, 6, 0));
    scene.add(label);

    const vehicleEntry = {
      id: vehicleId,
      mesh: vehicleMesh,
      label: label,
      segments: segments,
      lastSegmentIndex: 0,
      fallbackPosition: firstPosition || new THREE.Vector3(),
      stockEvents: stockEvents,
      lastStockEventIndex: 0,
      lastStockValue: initialStock,
      capacity: capacity,
    };
    vehicles.push(vehicleEntry);
    vehicleMap.set(vehicleId, vehicleEntry);
  });

  applyDepotFallbackEvents(depotStates, metadataDepotEvents);

  finalizeDepotStates(depotStates);

  const depotTimelineExtent = computeDepotTimelineExtent(depotStates);
  if (depotTimelineExtent > totalTime) {
    totalTime = depotTimelineExtent;
  }

  totalTime = totalTime || 1;

  const state = {
    play: true,
    speed: 1.0,
    time: 0,
    followVehicle: 'None',
    followHeight: 45,
    followDistance: 70,
    followSmoothing: 0.18,
    followOffset: new THREE.Vector3(0, 45, 70),
  };

  depotStates.forEach(function (depotState) {
    updateDepotStockDisplay(depotState, state.time);
  });

  const normalizeFollowOffset = () => {
    if (!state.followOffset) {
      state.followOffset = new THREE.Vector3(0, state.followHeight, state.followDistance);
    }
    const horizontal = new THREE.Vector3(state.followOffset.x, 0, state.followOffset.z);
    if (horizontal.lengthSq() < 1e-6) {
      horizontal.set(0, 0, 1);
    }
    horizontal.setLength(Math.max(state.followDistance, 5));
    state.followOffset.set(horizontal.x, state.followHeight, horizontal.z);
  };

  const onFollowParametersChanged = () => {
    if (state.followVehicle === 'None') {
      state.followOffset = new THREE.Vector3(0, state.followHeight, state.followDistance);
      return;
    }
    normalizeFollowOffset();
  };

  const onFollowSelectionChanged = (value) => {
    state.followVehicle = value;
    if (value === 'None') {
      controls.enabled = true;
      return;
    }
    const vehicle = value && typeof value === 'string' ? vehicleMap.get(value) : null;
    if (!vehicle) {
      state.followVehicle = 'None';
      controls.enabled = true;
      return;
    }
    controls.enabled = false;
    const offset = camera.position.clone().sub(vehicle.mesh.position);
    if (offset.lengthSq() < 1) {
      state.followOffset = new THREE.Vector3(0, state.followHeight, state.followDistance);
    } else {
      state.followOffset = offset;
      normalizeFollowOffset();
    }
    camera.position.copy(vehicle.mesh.position).add(state.followOffset);
    controls.target.copy(vehicle.mesh.position);
  };

  const updateFollowCamera = () => {
    if (state.followVehicle === 'None') {
      controls.enabled = true;
      return;
    }
    const vehicle = vehicleMap.get(state.followVehicle);
    if (!vehicle) {
      state.followVehicle = 'None';
      controls.enabled = true;
      return;
    }
    controls.enabled = false;
    const targetPos = vehicle.mesh.position.clone();
    const desiredPos = targetPos.clone().add(state.followOffset || new THREE.Vector3(0, state.followHeight, state.followDistance));
    camera.position.lerp(desiredPos, state.followSmoothing);
    controls.target.lerp(targetPos, state.followSmoothing);
  };

  const gui = new window.lil.GUI({ title: 'Playback' });
  gui.add(state, 'play').name('Play / Pause');
  gui.add(state, 'speed', 0.1, 10, 0.1).name('Speed');
  gui.add(state, 'time', 0, totalTime).name('Time').listen();
  if (vehicles.length) {
    const followOptions = ['None'].concat(vehicles.map(function (v) { return v.id; }));
    gui.add(state, 'followVehicle', followOptions)
      .name('Follow')
      .onChange(onFollowSelectionChanged);
    gui.add(state, 'followHeight', 5, 160, 1)
      .name('Follow Height')
      .onChange(onFollowParametersChanged);
    gui.add(state, 'followDistance', 10, 250, 1)
      .name('Follow Distance')
      .onChange(onFollowParametersChanged);
    gui.add(state, 'followSmoothing', 0.05, 0.4, 0.01)
      .name('Follow Smooth');
    onFollowSelectionChanged(state.followVehicle);
  }

  const clock = new THREE.Clock();

  function updateVehicle(vehicle, t) {
    if (!vehicle.segments.length) {
      vehicle.mesh.position.copy(vehicle.fallbackPosition);
      vehicle.label.position.copy(vehicle.mesh.position).add(new THREE.Vector3(0, 6, 0));
      updateVehicleStockDisplay(vehicle, t);
      return;
    }

    if (t <= vehicle.segments[0].startTime) {
      vehicle.mesh.position.copy(vehicle.segments[0].startPos);
      vehicle.label.position.copy(vehicle.mesh.position).add(new THREE.Vector3(0, 6, 0));
      updateVehicleStockDisplay(vehicle, t);
      return;
    }

    if (t >= vehicle.segments[vehicle.segments.length - 1].endTime) {
      vehicle.mesh.position.copy(vehicle.segments[vehicle.segments.length - 1].endPos);
      vehicle.label.position.copy(vehicle.mesh.position).add(new THREE.Vector3(0, 6, 0));
      updateVehicleStockDisplay(vehicle, t);
      return;
    }

    let segIndex = vehicle.lastSegmentIndex;
    const segments = vehicle.segments;
    let seg = segments[segIndex];
    if (!seg || t < seg.startTime || t > seg.endTime) {
      segIndex = segments.findIndex(function (s) { return t >= s.startTime && t <= s.endTime; });
      if (segIndex === -1) {
        segIndex = segments.length - 1;
      }
      seg = segments[segIndex];
      vehicle.lastSegmentIndex = segIndex;
    }

    const alpha = THREE.MathUtils.clamp((t - seg.startTime) / (seg.endTime - seg.startTime), 0, 1);
    vehicle.mesh.position.lerpVectors(seg.startPos, seg.endPos, alpha);
    vehicle.label.position.copy(vehicle.mesh.position).add(new THREE.Vector3(0, 6, 0));
    updateVehicleStockDisplay(vehicle, t);
  }

  function animate() {
    requestAnimationFrame(animate);
    const delta = clock.getDelta();
    if (state.play) {
      state.time += delta * state.speed;
      if (state.time > totalTime) {
        state.time = 0;
      }
    }

    vehicles.forEach(function (vehicle) {
      updateVehicle(vehicle, state.time);
    });

    depotStates.forEach(function (depotState) {
      updateDepotStockDisplay(depotState, state.time);
    });

    updateFollowCamera();

    controls.update();
    renderer.render(scene, camera);
  }

  animate();
  window.addEventListener('resize', function () { onResize(camera, renderer, container); });
}

function onResize(camera, renderer, container) {
  const width = container.clientWidth || window.innerWidth;
  const height = container.clientHeight || window.innerHeight;
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
  renderer.setSize(width, height);
}

function createLabel(text, color) {
  const canvas = document.createElement('canvas');
  canvas.width = 320;
  canvas.height = 128;
  drawLabel(canvas, text, color || '#fff');

  const texture = new THREE.CanvasTexture(canvas);
  texture.minFilter = THREE.LinearFilter;
  texture.wrapS = THREE.ClampToEdgeWrapping;
  texture.wrapT = THREE.ClampToEdgeWrapping;

  const material = new THREE.SpriteMaterial({ map: texture, transparent: true });
  const sprite = new THREE.Sprite(material);
  sprite.scale.set(18, 9, 1);
  sprite.userData.color = color || '#fff';
  return sprite;
}

function setLabelText(sprite, text, color) {
  if (!sprite || !sprite.material || !sprite.material.map) return;
  const texture = sprite.material.map;
  const canvas = texture.image;
  const tint = color || sprite.userData.color || '#fff';
  if (canvas && typeof canvas.getContext === 'function') {
    drawLabel(canvas, text, tint);
    texture.needsUpdate = true;
    sprite.userData.color = tint;
  }
}

function drawLabel(canvas, text, color) {
  const context = canvas.getContext('2d');
  if (!context) return;
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = 'rgba(10, 13, 21, 0.82)';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.strokeStyle = 'rgba(255, 255, 255, 0.12)';
  context.lineWidth = 2;
  context.strokeRect(4, 4, canvas.width - 8, canvas.height - 8);

  const lines = String(text || '').split('\n');
  context.fillStyle = color || '#fff';
  context.font = '34px "Segoe UI", sans-serif';
  context.textAlign = 'center';
  context.textBaseline = 'middle';
  const lineHeight = 42;
  const totalHeight = lineHeight * lines.length;
  for (let i = 0; i < lines.length; i += 1) {
    const y = canvas.height / 2 - totalHeight / 2 + lineHeight * i + lineHeight / 2;
    context.fillText(lines[i], canvas.width / 2, y);
  }
}

function generateColorPalette(count) {
  const colors = [];
  for (let i = 0; i < count; i += 1) {
    const hue = (i / Math.max(count, 1)) * 360;
    const color = new THREE.Color().setHSL(hue / 360, 0.6, 0.55);
    colors.push(color.getHex());
  }
  if (!colors.length) {
    colors.push(0xff5555);
  }
  return colors;
}


function buildDemandLookup(data) {
  const map = new Map();
  const exported = data && data.task_demands;
  if (exported && typeof exported === 'object') {
    Object.keys(exported).forEach(function (key) {
      map.set(String(key), Number(exported[key]));
    });
    return map;
  }

  const payload = data && data.payload ? data.payload : {};
  const taskData = payload.task_data || {};
  const ids = taskData.task_ids || [];
  const demandRows = taskData.demand || [];
  const demands = demandRows[0] || [];
  const length = Math.min(ids.length, demands.length);
  for (let i = 0; i < length; i += 1) {
    map.set(String(ids[i]), demands[i]);
  }
  return map;
}

function buildCapacityLookup(data) {
  const payload = data && data.payload ? data.payload : {};
  const fleet = payload.fleet_data || {};
  const ids = fleet.vehicle_ids || [];
  const capacityRows = fleet.capacities || [];
  const capacities = capacityRows[0] || [];
  const map = new Map();
  for (let i = 0; i < ids.length; i += 1) {
    const vehicleId = String(ids[i]);
    const capacity = typeof capacities[i] === 'number' ? capacities[i] : 0;
    map.set(vehicleId, capacity);
  }
  return map;
}

function computeStockEvents(route, arrivals, demandLookup) {
  const taskIds = route.task_ids || [];
  const typeSequence = route.type_sequence || [];
  const limit = Math.min(arrivals.length, taskIds.length);
  const events = [];
  let stock = 0;

  for (let i = 0; i < limit; i += 1) {
    const time = arrivals[i];
    const rawType = typeSequence[i] || inferTypeFromTaskId(taskIds[i]);
    const type = (rawType || '').toString().toLowerCase();
    if (type === 'depot') {
      stock = 0;
      events.push({ time: time, stock: stock });
      continue;
    }

    if (type === 'pickup' || type === 'delivery') {
      const taskId = taskIds[i];
      const demand = demandLookup.get(taskId);
      if (typeof demand === 'number' && !Number.isNaN(demand)) {
        const quantity = Math.abs(demand);
        if (type === 'pickup') {
          stock += quantity;
        } else {
          stock = Math.max(0, stock - quantity);
        }
      }
    }

    events.push({ time: time, stock: stock });
  }

  if (!events.length && arrivals.length) {
    events.push({ time: arrivals[0], stock: stock });
  }

  return events;
}

function updateVehicleStockDisplay(vehicle, time) {
  const events = vehicle.stockEvents;
  if (!events || !events.length) {
    if (vehicle.lastStockValue !== 0) {
      vehicle.lastStockValue = 0;
      setLabelText(vehicle.label, formatVehicleLabel(0, vehicle.capacity));
    }
    return;
  }

  if (time < events[0].time) {
    if (vehicle.lastStockValue !== 0) {
      vehicle.lastStockValue = 0;
      vehicle.lastStockEventIndex = 0;
      setLabelText(vehicle.label, formatVehicleLabel(0, vehicle.capacity));
    }
    return;
  }

  let index = vehicle.lastStockEventIndex || 0;
  index = Math.min(Math.max(index, 0), events.length - 1);

  while (index + 1 < events.length && time >= events[index + 1].time) {
    index += 1;
  }
  while (index > 0 && time < events[index].time) {
    index -= 1;
  }

  vehicle.lastStockEventIndex = index;
  const stock = events[index].stock;
  if (stock !== vehicle.lastStockValue) {
    vehicle.lastStockValue = stock;
    setLabelText(vehicle.label, formatVehicleLabel(stock, vehicle.capacity));
  }
}


function buildDepotStates(data, depotSet, storeIndexList, storeDemandMap, depotVisuals) {
  const states = new Map();
  const rawStock = (data && data.depot_stock) || {};
  const assignments = (data && data.assignments) || {};
  const fallbackTotals = new Map();

  storeIndexList.forEach(function (storeNode) {
    const demand = storeDemandMap.has(storeNode) ? storeDemandMap.get(storeNode) : 0;
    const assignedDepot = getAssignmentValue(assignments, storeNode);
    const depotId = Number(assignedDepot);
    if (Number.isFinite(depotId)) {
      fallbackTotals.set(depotId, (fallbackTotals.get(depotId) || 0) + (Number(demand) || 0));
    }
  });

  function ensureState(id) {
    const depotId = Number(id);
    if (!Number.isFinite(depotId)) return;
    let state = states.get(depotId);
    if (state) {
      if (!state.label && depotVisuals.has(depotId)) {
        state.label = depotVisuals.get(depotId).label;
      }
      return;
    }
    const initial = coerceDepotNumber(getAssignmentValue(rawStock, depotId), fallbackTotals.get(depotId));
    const visual = depotVisuals.get(depotId) || {};
    state = {
      id: depotId,
      initial: initial,
      events: [],
      lastIndex: 0,
      currentStock: initial,
      label: visual.label || null,
    };
    states.set(depotId, state);
  }

  depotSet.forEach(ensureState);
  depotVisuals.forEach(function (_, depotId) {
    ensureState(depotId);
  });

  return states;
}

function getAssignmentValue(source, key) {
  if (!source) return undefined;
  const variants = [key, Number(key), String(key)];
  for (let i = 0; i < variants.length; i += 1) {
    const candidate = variants[i];
    if (candidate == null) continue;
    if (Object.prototype.hasOwnProperty.call(source, candidate)) {
      return source[candidate];
    }
  }
  return undefined;
}

function coerceDepotNumber(value, fallback) {
  const primary = Number(value);
  if (Number.isFinite(primary)) {
    return Math.max(0, primary);
  }
  const secondary = Number(fallback);
  if (Number.isFinite(secondary)) {
    return Math.max(0, secondary);
  }
  return 0;
}

function recordDepotEventsForRoute(depotStates, route, arrivals, demandLookup, taskInfoById, depotSet) {
  if (!route) return;
  const taskIds = Array.isArray(route.task_ids) ? route.task_ids : [];
  const arrivalTimes = Array.isArray(arrivals) ? arrivals : [];
  const vehicleId = route.vehicle_id || route.vehicleID || route.id || '';

  for (let i = 0; i < taskIds.length; i += 1) {
    const taskId = taskIds[i];
    if (taskId == null) {
      continue;
    }
    const taskInfo = taskInfoById.get(String(taskId));
    if (!taskInfo) {
      continue;
    }
    const taskType = (taskInfo.type || '').toString().toLowerCase();
    if (taskType !== 'pickup') {
      continue;
    }
    const depotId = Number(taskInfo.depot_node);
    if (!Number.isFinite(depotId) || !depotSet.has(depotId)) {
      continue;
    }
    const quantity = Math.abs(Number(taskInfo.demand));
    if (!Number.isFinite(quantity) || quantity <= 0) {
      continue;
    }
    let time = arrivalTimes.length ? arrivalTimes[Math.min(i, arrivalTimes.length - 1)] : i;
    if (!Number.isFinite(time)) {
      time = i;
    }
    const storeNode = taskInfo.store_node != null ? Number(taskInfo.store_node) : null;
    const storeIndex = taskInfo.store_index != null ? Number(taskInfo.store_index) : null;

    appendDepotEvent(depotStates, depotId, {
      time: time,
      change: -quantity,
      quantity: quantity,
      vehicleId: vehicleId,
      taskId: taskId,
      storeNode: storeNode,
      storeIndex: storeIndex,
    });
  }
}

function appendDepotEvent(depotStates, depotId, details) {
  const numericId = Number(depotId);
  if (!Number.isFinite(numericId)) {
    return;
  }
  let state = depotStates.get(numericId);
  if (!state) {
    state = {
      id: numericId,
      initial: 0,
      events: [],
      lastIndex: 0,
      currentStock: 0,
      label: null,
    };
    depotStates.set(numericId, state);
  }
  const events = state.events;
  const previousStock = events.length ? events[events.length - 1].stock : state.initial;
  const change = Number(details && details.change);
  const stock = Math.max(0, previousStock + (Number.isFinite(change) ? change : 0));
  const entry = {
    time: Number.isFinite(details && details.time) ? Number(details.time) : 0,
    stock: stock,
    change: Number.isFinite(change) ? change : 0,
    quantity: Number.isFinite(details && details.quantity) ? details.quantity : 0,
    vehicleId: details ? details.vehicleId || null : null,
    taskId: details ? details.taskId || null : null,
    storeNode: details && details.storeNode != null ? details.storeNode : null,
    storeIndex: details && details.storeIndex != null ? details.storeIndex : null,
  };
  events.push(entry);
  state.currentStock = stock;
}

function applyDepotFallbackEvents(depotStates, metadataEvents) {
  if (!Array.isArray(metadataEvents) || !metadataEvents.length) return;
  const usageOrder = new Map();
  const allowFallback = new Map();

  metadataEvents.forEach(function (event) {
    if (!event) return;
    const depotId = Number(event.depot_node);
    if (!Number.isFinite(depotId)) return;
    const state = depotStates.get(depotId);
    if (!state) return;

    let canUse = allowFallback.get(depotId);
    if (canUse === undefined) {
      const hasEvents = Array.isArray(state.events) && state.events.length > 0;
      canUse = !hasEvents;
      allowFallback.set(depotId, canUse);
    }
    if (!canUse) return;

    const demand = Math.abs(Number(event.demand));
    const remaining = Number(event.remaining_stock);
    if (!Number.isFinite(demand) || demand <= 0) return;
    const index = usageOrder.get(depotId) || 0;
    usageOrder.set(depotId, index + 1);
    const stock = Number.isFinite(remaining) ? Math.max(0, remaining) : Math.max(0, (state.events.length ? state.events[state.events.length - 1].stock : state.initial) - demand);
    if (!Array.isArray(state.events)) {
      state.events = [];
    }
    const entry = {
      time: index + 1,
      stock: stock,
      change: -demand,
      quantity: demand,
      vehicleId: event.vehicle_id || null,
      taskId: event.task_id || null,
      storeNode: event.store_node != null ? Number(event.store_node) : null,
      storeIndex: event.store_index != null ? Number(event.store_index) : null,
    };
    state.events.push(entry);
    state.currentStock = stock;
  });
}

function computeDepotTimelineExtent(depotStates) {
  let maxTime = 0;
  depotStates.forEach(function (state) {
    if (!state || !Array.isArray(state.events)) return;
    state.events.forEach(function (event) {
      if (!event) return;
      const value = Number(event.time);
      if (Number.isFinite(value) && value > maxTime) {
        maxTime = value;
      }
    });
  });
  return maxTime;
}

function finalizeDepotStates(depotStates) {
  depotStates.forEach(function (state) {
    if (!state) return;
    if (Array.isArray(state.events) && state.events.length > 1) {
      state.events.sort(function (a, b) {
        if (a.time === b.time) {
          return (a.change || 0) - (b.change || 0);
        }
        return (a.time || 0) - (b.time || 0);
      });
    }
    state.lastIndex = 0;
    state.currentStock = state.initial;
    if (state.label) {
      setLabelText(state.label, formatDepotLabel(state.id, state.initial, state.initial));
    }
  });
}

function updateDepotStockDisplay(depotState, time) {
  if (!depotState) return;
  const events = depotState.events || [];
  let stock = depotState.initial;
  let index = 0;

  if (events.length) {
    if (time < events[0].time) {
      stock = depotState.initial;
      index = 0;
    } else {
      index = depotState.lastIndex || 0;
      index = Math.min(Math.max(index, 0), events.length - 1);
      while (index + 1 < events.length && time >= events[index + 1].time) {
        index += 1;
      }
      while (index > 0 && time < events[index].time) {
        index -= 1;
      }
      stock = events[index].stock;
    }
  }

  if (stock !== depotState.currentStock || index !== (depotState.lastIndex || 0)) {
    depotState.currentStock = stock;
    depotState.lastIndex = index;
    if (depotState.label) {
      setLabelText(depotState.label, formatDepotLabel(depotState.id, stock, depotState.initial));
    }
  }
}

function formatDepotLabel(depotId, stock, initial) {
  const header = 'Depot ' + depotId;
  const current = Math.max(0, Math.round(stock || 0));
  const baseline = Math.max(0, Math.round(initial || 0));
  if (baseline > 0) {
    return header + '\nstock ' + current + '/' + baseline;
  }
  return header + '\nstock ' + current;
}


function parseStoreIndexFromTaskId(taskId) {
  if (taskId == null) return null;
  const match = String(taskId).match(/(\d+)/);
  if (!match) return null;
  const value = Number(match[1]);
  return Number.isFinite(value) ? value : null;
}

function formatVehicleLabel(stock, capacity) {
  const current = Math.round(stock || 0);
  if (capacity && Number.isFinite(capacity)) {
    return 'stock ' + current + '/' + Math.round(capacity);
  }
  return 'stock ' + current;
}

function inferTypeFromTaskId(taskId) {
  if (!taskId) return '';
  const value = String(taskId).toLowerCase();
  if (value.includes('pickup')) return 'pickup';
  if (value.includes('drop') || value.includes('delivery')) return 'delivery';
  return '';
}
