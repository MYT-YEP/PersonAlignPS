// Only the macOS package imports this host adapter.
const ps = require("photoshop");
const api = ps.imaging || ps.imaging_beta;
const supported = api && ["getPixels", "createImageDataFromBuffer", "putPixels"]
  .every((name) => typeof api[name] === "function");

async function getPixels(options) {
  if (!supported) {
    throw new Error("此版本的 Photoshop 缺少像素读写接口，请更新至 Photoshop 2024 或更高版本。");
  }
  try {
    return await api.getPixels(options);
  } catch (error) {
    if (Number(error && error.code) === -32005 || /-32005|无法更新智能对象文件/.test(String(error))) {
      throw new Error("Photoshop 无法更新智能对象（-32005）。请检查链接文件，或将可正常显示的图层副本栅格化后重新选择。");
    }
    throw error;
  }
}

module.exports = {
  app: ps.app,
  core: ps.core,
  imaging: {
    getPixels,
    createImageDataFromBuffer: (...args) => api.createImageDataFromBuffer(...args),
    putPixels: (...args) => api.putPixels(...args),
  },
};
