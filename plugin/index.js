const { app, core, imaging } = require("photoshop");
const { entrypoints } = require("uxp");

const SERVICE_URL = "http://127.0.0.1:8765";
const ANALYSIS_MAX_SIDE = 1024;
const SILHOUETTE_ANALYSIS_MAX_SIDE = 2048;
const MAX_SOURCE_PIXELS = 120000000;

const state = {
  documentId: null,
  source: null,
  target: null,
  busy: false,
  initialized: false,
};

function byId(id) {
  return document.getElementById(id);
}

function errorMessage(error) {
  if (!error) {
    return "未知错误";
  }
  return error.message || String(error);
}

function utf8Encode(text) {
  const bytes = [];
  for (let index = 0; index < text.length; index += 1) {
    let codePoint = text.charCodeAt(index);
    if (codePoint >= 0xd800 && codePoint <= 0xdbff && index + 1 < text.length) {
      const low = text.charCodeAt(index + 1);
      if (low >= 0xdc00 && low <= 0xdfff) {
        codePoint = 0x10000 + ((codePoint - 0xd800) << 10) + (low - 0xdc00);
        index += 1;
      }
    }
    if (codePoint <= 0x7f) {
      bytes.push(codePoint);
    } else if (codePoint <= 0x7ff) {
      bytes.push(0xc0 | (codePoint >> 6));
      bytes.push(0x80 | (codePoint & 0x3f));
    } else if (codePoint <= 0xffff) {
      bytes.push(0xe0 | (codePoint >> 12));
      bytes.push(0x80 | ((codePoint >> 6) & 0x3f));
      bytes.push(0x80 | (codePoint & 0x3f));
    } else {
      bytes.push(0xf0 | (codePoint >> 18));
      bytes.push(0x80 | ((codePoint >> 12) & 0x3f));
      bytes.push(0x80 | ((codePoint >> 6) & 0x3f));
      bytes.push(0x80 | (codePoint & 0x3f));
    }
  }
  return new Uint8Array(bytes);
}

function utf8Decode(bytes) {
  let text = "";
  for (let index = 0; index < bytes.length; index += 1) {
    const first = bytes[index];
    let codePoint;
    if (first <= 0x7f) {
      codePoint = first;
    } else if ((first & 0xe0) === 0xc0) {
      codePoint = ((first & 0x1f) << 6) | (bytes[++index] & 0x3f);
    } else if ((first & 0xf0) === 0xe0) {
      codePoint =
        ((first & 0x0f) << 12) |
        ((bytes[++index] & 0x3f) << 6) |
        (bytes[++index] & 0x3f);
    } else {
      codePoint =
        ((first & 0x07) << 18) |
        ((bytes[++index] & 0x3f) << 12) |
        ((bytes[++index] & 0x3f) << 6) |
        (bytes[++index] & 0x3f);
    }
    if (codePoint <= 0xffff) {
      text += String.fromCharCode(codePoint);
    } else {
      codePoint -= 0x10000;
      text += String.fromCharCode(
        0xd800 + (codePoint >> 10),
        0xdc00 + (codePoint & 0x3ff)
      );
    }
  }
  return text;
}

function numberValue(value) {
  if (typeof value === "number") {
    return value;
  }
  if (value && typeof value.value === "number") {
    return value.value;
  }
  return Number(value);
}

function layerBounds(layer) {
  const bounds = layer.boundsNoEffects || layer.bounds;
  return {
    left: numberValue(bounds.left),
    top: numberValue(bounds.top),
    right: numberValue(bounds.right),
    bottom: numberValue(bounds.bottom),
  };
}

function setStatus(message, kind, detail) {
  const indicator = byId("statusIndicator");
  indicator.className = `status-indicator${kind ? ` ${kind}` : ""}`;
  byId("statusText").textContent = message;
  byId("resultText").textContent = detail || "";
}

function setBusy(busy) {
  state.busy = busy;
  const controls = [
    "setSourceButton",
    "setTargetButton",
    "alignButton",
    "checkServiceButton",
    "refreshButton",
  ];
  for (const id of controls) {
    byId(id).disabled = busy;
  }
  byId("alignButton").textContent = busy ? "正在处理..." : "人物自动对齐";
}

function activeLayer() {
  if (!app.documents.length) {
    throw new Error("请先打开一个 Photoshop 文档。");
  }
  const documentRef = app.activeDocument;
  if (!documentRef.activeLayers.length) {
    throw new Error("请先在图层面板中选择一个图层。");
  }
  return { documentRef, layer: documentRef.activeLayers[0] };
}

function rememberLayer(role) {
  try {
    const { documentRef, layer } = activeLayer();
    if (state.documentId !== null && state.documentId !== documentRef.id) {
      state.source = null;
      state.target = null;
    }
    const otherRole = role === "source" ? "target" : "source";
    if (state[otherRole] && state[otherRole].id === layer.id) {
      throw new Error("原人物图层和 AI 合成图层不能是同一个图层。");
    }
    state.documentId = documentRef.id;
    state[role] = {
      id: layer.id,
      name: layer.name,
    };
    renderLayerState();
    setStatus(
      state.source && state.target ? "图层已就绪" : "请继续选择另一个人物图层",
      state.source && state.target ? "success" : ""
    );
  } catch (error) {
    setStatus(errorMessage(error), "error");
  }
}

function renderLayerState() {
  const sourceNode = byId("sourceLayerName");
  const targetNode = byId("targetLayerName");
  sourceNode.textContent = state.source ? state.source.name : "未设置";
  targetNode.textContent = state.target ? state.target.name : "未设置";
  sourceNode.className = `layer-value${state.source ? " is-set" : ""}`;
  targetNode.className = `layer-value${state.target ? " is-set" : ""}`;
}

function findLayerById(layers, id) {
  for (const layer of layers) {
    if (layer.id === id) {
      return layer;
    }
    if (layer.layers && layer.layers.length) {
      const found = findLayerById(layer.layers, id);
      if (found) {
        return found;
      }
    }
  }
  return null;
}

function resolveLayers() {
  if (!state.source || !state.target || state.documentId === null) {
    throw new Error("请先设置原人物图层和 AI 合成图层。");
  }
  if (!app.documents.length || app.activeDocument.id !== state.documentId) {
    throw new Error("当前文档已变化，请重新设置两个图层。");
  }
  if (state.source.id === state.target.id) {
    throw new Error("原人物和 AI 合成图层不能是同一个图层。");
  }
  const documentRef = app.activeDocument;
  const sourceLayer = findLayerById(documentRef.layers, state.source.id);
  const targetLayer = findLayerById(documentRef.layers, state.target.id);
  if (!sourceLayer || !targetLayer) {
    throw new Error("指定图层已被删除，请重新设置。");
  }
  return { documentRef, sourceLayer, targetLayer };
}

function convertToRgba(data, components, width, height) {
  const pixelCount = width * height;
  if (components === 4) {
    return new Uint8Array(data);
  }
  const rgba = new Uint8Array(pixelCount * 4);
  if (components === 3) {
    for (let sourceIndex = 0, targetIndex = 0; sourceIndex < data.length; sourceIndex += 3) {
      rgba[targetIndex++] = data[sourceIndex];
      rgba[targetIndex++] = data[sourceIndex + 1];
      rgba[targetIndex++] = data[sourceIndex + 2];
      rgba[targetIndex++] = 255;
    }
    return rgba;
  }
  if (components === 1) {
    for (let sourceIndex = 0, targetIndex = 0; sourceIndex < data.length; sourceIndex += 1) {
      const value = data[sourceIndex];
      rgba[targetIndex++] = value;
      rgba[targetIndex++] = value;
      rgba[targetIndex++] = value;
      rgba[targetIndex++] = 255;
    }
    return rgba;
  }
  throw new Error(`不支持 ${components} 通道的图层。`);
}

function scaleBoundsForPyramid(bounds, level) {
  const scale = Math.pow(2, level || 0);
  return {
    left: numberValue(bounds.left) * scale,
    top: numberValue(bounds.top) * scale,
    right: numberValue(bounds.right) * scale,
    bottom: numberValue(bounds.bottom) * scale,
  };
}

async function readLayerPixels(documentRef, layer, maxSide) {
  const requestedBounds = layerBounds(layer);
  const width = requestedBounds.right - requestedBounds.left;
  const height = requestedBounds.bottom - requestedBounds.top;
  if (width <= 0 || height <= 0) {
    throw new Error(`图层“${layer.name}”没有可读取的像素。`);
  }

  const options = {
    documentID: documentRef.id,
    layerID: layer.id,
    sourceBounds: requestedBounds,
    colorSpace: "RGB",
    colorProfile: "sRGB IEC61966-2.1",
    componentSize: 8,
    applyAlpha: false,
  };
  if (maxSide) {
    if (width >= height) {
      options.targetSize = { width: Math.min(maxSide, Math.ceil(width)) };
    } else {
      options.targetSize = { height: Math.min(maxSide, Math.ceil(height)) };
    }
  }

  let result;
  try {
    result = await core.executeAsModal(
      () => imaging.getPixels(options),
      { commandName: `读取图层：${layer.name}` }
    );
  } catch (error) {
    throw new Error(`无法读取图层“${layer.name}”：${errorMessage(error)}`);
  }
  try {
    const image = result.imageData;
    const data = await image.getData({ chunky: true });
    const rgba = convertToRgba(data, image.components, image.width, image.height);
    const actualBounds = result.sourceBounds
      ? scaleBoundsForPyramid(result.sourceBounds, result.level)
      : requestedBounds;
    return {
      pixels: rgba,
      meta: {
        width: image.width,
        height: image.height,
        components: 4,
        byteLength: rgba.byteLength,
        bounds: actualBounds,
      },
    };
  } finally {
    result.imageData.dispose();
  }
}

function encodePacket(header, parts) {
  const headerBytes = utf8Encode(JSON.stringify(header));
  let totalLength = 4 + headerBytes.byteLength;
  for (const part of parts) {
    totalLength += part.byteLength;
  }
  const packet = new Uint8Array(totalLength);
  new DataView(packet.buffer).setUint32(0, headerBytes.byteLength, true);
  packet.set(headerBytes, 4);
  let offset = 4 + headerBytes.byteLength;
  for (const part of parts) {
    packet.set(part, offset);
    offset += part.byteLength;
  }
  return packet;
}

function decodePacket(arrayBuffer) {
  if (arrayBuffer.byteLength < 4) {
    throw new Error("本地服务返回了无效数据。");
  }
  const view = new DataView(arrayBuffer);
  const headerLength = view.getUint32(0, true);
  const payloadOffset = 4 + headerLength;
  if (headerLength <= 0 || payloadOffset > arrayBuffer.byteLength) {
    throw new Error("本地服务返回的数据头不完整。");
  }
  const headerBytes = new Uint8Array(arrayBuffer, 4, headerLength);
  const header = JSON.parse(utf8Decode(headerBytes));
  const payload = new Uint8Array(arrayBuffer, payloadOffset);
  return { header, payload };
}

async function serviceJson(path, options) {
  let response;
  try {
    response = await fetch(`${SERVICE_URL}${path}`, options);
  } catch (error) {
    throw new Error(
      `无法连接本地服务，请先双击“启动服务.cmd”。UXP：${errorMessage(error)}`
    );
  }
  let data;
  try {
    data = await response.json();
  } catch (error) {
    throw new Error("本地服务返回了无法解析的结果。");
  }
  if (!response.ok || !data.ok) {
    throw new Error(data.error || `本地服务错误：HTTP ${response.status}`);
  }
  return data;
}

async function reportClientError(phase, error) {
  try {
    await fetch(`${SERVICE_URL}/client-log`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        phase,
        message: errorMessage(error),
        stack: error && error.stack ? String(error.stack) : "",
      }),
    });
  } catch (reportError) {
    // Diagnostics must never replace the original Photoshop error.
  }
}

async function checkService() {
  if (state.busy) {
    return;
  }
  setBusy(true);
  setStatus("正在检查本地服务", "working");
  try {
    const health = await serviceJson("/health");
    setStatus(
      "本地服务已连接",
      "success",
      `版本 ${health.version} · Python ${health.python}`
    );
  } catch (error) {
    setStatus(error.message, "error");
  } finally {
    setBusy(false);
  }
}

function readPickerValue(id, fallback) {
  const picker = byId(id);
  return picker.value || fallback;
}

async function requestAlignment(source, target, mode, priority) {
  const header = {
    source: source.meta,
    target: target.meta,
    mode,
    priority,
  };
  const packet = encodePacket(header, [source.pixels, target.pixels]);
  return serviceJson("/align", {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: packet.buffer,
  });
}

async function requestWarp(source, matrix, documentRef, interpolation) {
  const header = {
    source: source.meta,
    matrix,
    interpolation,
    document: {
      width: Math.round(numberValue(documentRef.width)),
      height: Math.round(numberValue(documentRef.height)),
    },
  };
  const packet = encodePacket(header, [source.pixels]);
  let response;
  try {
    response = await fetch(`${SERVICE_URL}/warp`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: packet.buffer,
    });
  } catch (error) {
    throw new Error("变换过程中与本地服务断开连接。");
  }
  if (!response.ok) {
    let message = `图像变换失败：HTTP ${response.status}`;
    try {
      const errorData = await response.json();
      message = errorData.error || message;
    } catch (error) {
      // Keep the HTTP fallback message.
    }
    throw new Error(message);
  }
  return decodePacket(await response.arrayBuffer());
}

async function createResultLayer(documentRef, sourceLayer, packet, opacity) {
  const { header, payload } = packet;
  if (!header.ok || payload.byteLength !== header.byteLength) {
    throw new Error("本地服务返回的图像长度不正确。");
  }

  await core.executeAsModal(
    async () => {
      const resultLayer = await documentRef.createPixelLayer({
        name: `${sourceLayer.name} - 人物对齐`,
        opacity,
      });
      const imageData = await imaging.createImageDataFromBuffer(payload, {
        width: header.width,
        height: header.height,
        components: 4,
        chunky: true,
        colorSpace: "RGB",
        colorProfile: "sRGB IEC61966-2.1",
      });
      try {
        await imaging.putPixels({
          documentID: documentRef.id,
          layerID: resultLayer.id,
          imageData,
          replace: true,
          targetBounds: {
            left: header.bounds.left,
            top: header.bounds.top,
          },
          commandName: "人物自动对齐",
        });
      } finally {
        imageData.dispose();
      }
      resultLayer.name = `${sourceLayer.name} - 人物对齐`;
      resultLayer.opacity = opacity;
    },
    { commandName: "人物自动对齐" }
  );
}

async function runAlignment() {
  if (state.busy) {
    return;
  }
  setBusy(true);
  byId("resultText").textContent = "";
  let phase = "准备图层";
  try {
    const { documentRef, sourceLayer, targetLayer } = resolveLayers();
    const mode = readPickerValue("modeSelect", "auto");
    const priority = readPickerValue("prioritySelect", "face");
    const interpolation = readPickerValue("qualitySelect", "lanczos");
    const opacity = Math.max(1, Math.min(100, Number(byId("opacityInput").value) || 100));
    const analysisMaxSide =
      priority === "silhouette"
        ? SILHOUETTE_ANALYSIS_MAX_SIDE
        : ANALYSIS_MAX_SIDE;

    phase = "读取人物预览";
    setStatus("正在读取人物图层", "working", "请稍候");
    const sourcePreview = await readLayerPixels(
      documentRef,
      sourceLayer,
      analysisMaxSide
    );
    const targetPreview = await readLayerPixels(
      documentRef,
      targetLayer,
      analysisMaxSide
    );

    phase = "匹配人体关键点";
    setStatus("正在匹配人体关键点", "working", "正在调用本地服务");
    const alignment = await requestAlignment(
      sourcePreview,
      targetPreview,
      mode,
      priority
    );

    phase = "读取原人物完整像素";
    setStatus("正在读取原人物完整像素", "working");
    const sourceFull = await readLayerPixels(documentRef, sourceLayer, null);
    const fullPixels = sourceFull.meta.width * sourceFull.meta.height;
    if (fullPixels > MAX_SOURCE_PIXELS) {
      throw new Error("原人物图层超过 1.2 亿像素，请先缩小图层范围后再试。");
    }

    phase = "生成并写回对齐图层";
    setStatus("正在生成对齐图层", "working");
    const warped = await requestWarp(
      sourceFull,
      alignment.matrix,
      documentRef,
      interpolation
    );
    await createResultLayer(documentRef, sourceLayer, warped, opacity);

    const confidence = Math.round(alignment.confidence * 100);
    const errorValue =
      alignment.denseMedianErrorPx ??
      alignment.contourTrimmedMeanErrorPx ??
      alignment.jointMedianErrorPx ??
      alignment.weightedMedianErrorPx ??
      alignment.medianErrorPx;
    const error = Number(errorValue).toFixed(1);
    const errorLabel =
      alignment.denseMedianErrorPx !== undefined
        ? "密集匹配误差"
        : alignment.alignmentFocus === "silhouette"
        ? "轮廓截尾误差"
        : "加权中位误差";
    const refinement = alignment.refinementApplied ? " · 亚像素精修" : "";
    const poseMismatch =
      alignment.headPoseMismatch ||
      alignment.silhouetteMismatch ||
      alignment.torsoPoseMismatch;
    const poseWarning = alignment.headPoseMismatch
      ? " · 面部姿态差异较大"
      : alignment.silhouetteMismatch || alignment.torsoPoseMismatch
        ? " · 整体轮廓差异较大"
        : "";
    setStatus(
      "人物对齐完成",
      confidence >= 70 && !poseMismatch ? "success" : "warning",
      `${alignment.modelLabel}${refinement}${poseWarning} · 置信度 ${confidence}% · ${errorLabel} ${error}px`
    );
  } catch (error) {
    console.error(error);
    const message = errorMessage(error);
    setStatus("人物对齐失败", "error", `${phase}：${message}`);
    await reportClientError(phase, error);
  } finally {
    setBusy(false);
  }
}

function refreshState() {
  try {
    if (state.documentId !== null && app.documents.length) {
      const documentRef = app.activeDocument;
      if (documentRef.id !== state.documentId) {
        state.documentId = null;
        state.source = null;
        state.target = null;
      } else {
        if (state.source && !findLayerById(documentRef.layers, state.source.id)) {
          state.source = null;
        }
        if (state.target && !findLayerById(documentRef.layers, state.target.id)) {
          state.target = null;
        }
      }
    }
    renderLayerState();
    setStatus(
      state.source && state.target ? "图层已就绪" : "请选择两个人物图层",
      state.source && state.target ? "success" : ""
    );
  } catch (error) {
    setStatus(error.message, "error");
  }
}

function attachEvents() {
  if (state.initialized) {
    return;
  }
  const requiredIds = [
    "setSourceButton",
    "setTargetButton",
    "alignButton",
    "checkServiceButton",
    "refreshButton",
    "sourceLayerName",
    "targetLayerName",
    "statusText",
    "resultText",
  ];
  const missingIds = requiredIds.filter((id) => !byId(id));
  if (missingIds.length) {
    throw new Error(`面板初始化失败，缺少控件：${missingIds.join(", ")}`);
  }

  state.initialized = true;
  const multi = require("./multi.js").createController({
    state, byId, resolveLayers, readLayerPixels, encodePacket, decodePacket,
    serviceJson, setBusy, setStatus, numberValue, layerBounds,
  });
  byId("setSourceButton").addEventListener("click", () => { rememberLayer("source"); multi.layersChanged(); });
  byId("setTargetButton").addEventListener("click", () => { rememberLayer("target"); multi.layersChanged(); });
  byId("alignButton").addEventListener("click", () => multi.enabled() ? multi.run() : runAlignment());
  byId("checkServiceButton").addEventListener("click", checkService);
  byId("refreshButton").addEventListener("click", () => {
    if (state.busy) return;
    multi.reset();
    state.source = null;
    state.target = null;
    state.documentId = null;
    renderLayerState();
    setStatus("已清空图层选择", "", "请重新设置原人物图层和 AI 合成图层");
  });
  renderLayerState();
  refreshState();
}

entrypoints.setup({
  panels: {
    personAlignPanel: {
      show() {
        if (state.initialized) {
          refreshState();
        }
      },
    },
  },
});

try {
  attachEvents();
} catch (error) {
  console.error("Person Align panel initialization failed", error);
  const statusNode = byId("statusText");
  const resultNode = byId("resultText");
  if (statusNode) {
    statusNode.textContent = "插件界面初始化失败";
  }
  if (resultNode) {
    resultNode.textContent = error.message || String(error);
  }
}
