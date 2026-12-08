import { readdirSync, readFileSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { extname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { brotliCompressSync, constants, gzipSync } from "node:zlib";

const TARGET_EXTS = new Set([".js", ".mjs", ".css", ".svg"]);
const assetsDir = fileURLToPath(new URL("../dist/assets", import.meta.url));

function walkFiles(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      walkFiles(full, out);
    } else if (entry.isFile()) {
      out.push(full);
    }
  }
  return out;
}

function fmtKb(bytes) {
  return `${(bytes / 1024).toFixed(2)} kB`;
}

function fmtRatio(compressed, raw) {
  if (raw <= 0) return "0.0%";
  const saved = ((1 - compressed / raw) * 100).toFixed(1);
  return `-${saved}%`;
}

let dirStat;
try {
  dirStat = statSync(assetsDir);
} catch {
  console.error(`[precompress] assets directory not found: ${assetsDir}`);
  process.exit(1);
}
if (!dirStat.isDirectory()) {
  console.error(`[precompress] not a directory: ${assetsDir}`);
  process.exit(1);
}

const startedAt = performance.now();
const allFiles = walkFiles(assetsDir);
const allFileSet = new Set(allFiles);

// Remove orphan .br / .gz sidecars whose source file no longer exists
let removedOrphans = 0;
for (const file of allFiles) {
  if (file.endsWith(".br") || file.endsWith(".gz")) {
    const sourceFile = file.slice(0, -3);
    if (!allFileSet.has(sourceFile) || !TARGET_EXTS.has(extname(sourceFile).toLowerCase())) {
      unlinkSync(file);
      removedOrphans += 1;
    }
  }
}

const targets = allFiles
  .filter((file) => TARGET_EXTS.has(extname(file).toLowerCase()))
  .sort();

let totalRaw = 0;
let totalBr = 0;
let totalGz = 0;

for (const file of targets) {
  const raw = readFileSync(file);
  const br = brotliCompressSync(raw, {
    params: {
      [constants.BROTLI_PARAM_QUALITY]: 11,
      [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT,
      [constants.BROTLI_PARAM_SIZE_HINT]: raw.length,
    },
  });
  const gz = gzipSync(raw, { level: 9 });

  writeFileSync(`${file}.br`, br);
  writeFileSync(`${file}.gz`, gz);

  totalRaw += raw.length;
  totalBr += br.length;
  totalGz += gz.length;

  const rel = relative(assetsDir, file);
  console.log(
    `[precompress] ${rel.padEnd(36)} ${fmtKb(raw.length).padStart(10)} | br ${fmtKb(br.length).padStart(9)} (${fmtRatio(br.length, raw.length)}) | gz ${fmtKb(gz.length).padStart(9)} (${fmtRatio(gz.length, raw.length)})`
  );
}

const elapsedMs = Math.round(performance.now() - startedAt);
const orphanNote = removedOrphans > 0 ? `, cleaned ${removedOrphans} orphan sidecars` : "";
console.log(
  `[precompress] ${targets.length} files in ${elapsedMs}ms${orphanNote}: raw ${fmtKb(totalRaw)} -> br ${fmtKb(totalBr)} (${fmtRatio(totalBr, totalRaw)}), gz ${fmtKb(totalGz)} (${fmtRatio(totalGz, totalRaw)})`
);
