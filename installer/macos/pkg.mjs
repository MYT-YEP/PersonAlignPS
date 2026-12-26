// Build a macOS product archive on any OS. Normalize POSIX modes before writing
// both cpio and Bom, since Windows does not represent executable bits.
import fs from "node:fs/promises";
import path from "node:path";
import assert from "node:assert/strict";
import { buildComponentPackage } from "./node_modules/@electron/osx-sign/dist/pkg-utils/pkg.js";
import { walkTree } from "./node_modules/@electron/osx-sign/dist/pkg-utils/walk.js";
import { cpioStream, newCpioWriteResult } from "./node_modules/@electron/osx-sign/dist/pkg-utils/cpio-writer.js";
import { gzipStream } from "./node_modules/@electron/osx-sign/dist/pkg-utils/gzip.js";
import { renderDistribution } from "./node_modules/@electron/osx-sign/dist/pkg-utils/distribution.js";
import { readBom } from "./node_modules/@electron/osx-sign/dist/pkg-utils/bom-reader.js";
import { writeXar } from "./node_modules/@electron/osx-sign/dist/pkg-utils/xar.js";

const [app, output] = process.argv.slice(2);
const scripts = path.join(import.meta.dirname, "scripts");
const pkg = await buildComponentPackage({
  app, scripts, installLocation: "/Applications",
  transformEntry(entry) {
    if (entry.path === ".") return { gid: 80, mode: 0o775 };
    const executable = entry.type === "directory" || entry.path.endsWith("/MacOS/PersonAlignService")
      || /\.(so|dylib)$/.test(entry.path);
    return { mode: executable ? 0o755 : 0o644 };
  },
});
const tree = await walkTree(scripts, {
  rootStat: "self", ownership: "root", transformEntry: () => ({ mode: 0o755 }),
});
assert.deepEqual(tree.children.map(c => c.name).sort(), ["postinstall", "preinstall"]);
for (const entry of tree.children) {
  const source = await fs.readFile(entry.sourcePath, "utf-8");
  assert(source.startsWith("#!/bin/bash\n") && !source.includes("\r"));
  assert(pkg.packageInfo.includes(Buffer.from('file="./' + entry.name + '"')));
}
const scriptData = await gzipStream(cpioStream(tree, newCpioWriteResult()));
const bom = readBom(pkg.bom);
assert.equal(bom.paths.length, pkg.numberOfFiles + 1);
assert.equal(bom.paths.find(p => p.path.endsWith("/MacOS/PersonAlignService")).mode & 0o777, 0o755);
assert.equal(pkg.hostArchitectures.split(",").sort().join(","), "arm64,x86_64");
const component = "PersonAlignPS.pkg";
const distribution = renderDistribution({
  ...pkg, packageRef: component, productStyle: true,
  title: "人物自动对齐 " + pkg.version + " · Mac 兼容版",
}).replace("<options ", '<domains enable_anywhere="false" enable_currentUserHome="false" enable_localSystem="true"/>\n    <options ')
  .replace("<choices-outline>", '<welcome file="welcome.html"/>\n    <conclusion file="conclusion.html"/>\n    <choices-outline>');

function page(name, heading, body) {
  const html = '<html lang="zh-CN"><head><meta charset="utf-8"><style>body{font:14px -apple-system;line-height:1.55}h2{font-size:20px}p{margin-bottom:12px}</style></head><body><h2>'
    + heading + "</h2>" + body + "</body></html>";
  return { name, parts: [Buffer.from(html)], compress: true };
}
const welcome = page("welcome.html", "人物自动对齐 " + pkg.version,
  "<p>请先保存文档并退出 Photoshop 与旧版本地服务。</p>" +
  "<p>此测试版适用于 macOS 14.5 及以上系统，包含 Apple 芯片和 Intel 运行库、单人和多人模型。全程离线安装。</p>" +
  "<p>服务安装到“应用程序”。安装器会向标准目录中的 Photoshop 2023（24.4 起）至 2026 复制面板。部分 2023 构建缺少所需接口，推荐 2024 及以上。</p>" +
  "<p>制作人及版权所有者　麦芽糖的羟基</p>");
const conclusion = page("conclusion.html", "启动本地服务",
  "<p>双击桌面或“应用程序”中的“人物自动对齐本地服务”，等待显示“服务已就绪”。最小化窗口可以继续运行。</p>" +
  "<p>重新打开 Photoshop，从“增效工具”打开“人物自动对齐”，点击“检查本地服务”。</p>" +
  "<p>如果菜单中没有面板，退出 Photoshop，在服务窗口点“显示面板文件”。把选中的整个文件夹复制到 Photoshop 应用旁的 Plug-ins 目录，再启动 Photoshop。</p>");
await writeXar(output, [
  { name: component, children: [
    { name: "Bom", parts: [pkg.bom], compress: true },
    { name: "PackageInfo", parts: [pkg.packageInfo], compress: true },
    { name: "Payload", parts: pkg.payload },
    { name: "Scripts", parts: scriptData },
  ] },
  { name: "Resources", children: [welcome, conclusion] },
  { name: "Distribution", parts: [Buffer.from(distribution)], compress: true },
]);
console.log("PKG", pkg.version, pkg.numberOfFiles, "files and folders,", pkg.installKBytes, "KiB");
