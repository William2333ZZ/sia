#!/usr/bin/env node
// SIA console · concept — the local front-end service for the "Ledger" prototype.
//
// Node's own modules only: no dependencies, no build step. It serves the page from public/, answers
// a small JSON API, and keeps the sample inbox and Leader chat in memory.
//
// What it does not do: it runs no "sia" command and files no issue. Every action answers with the
// command the real console would run, and changes only this process's memory.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { loadData, formatAt } from "./server/data.js";
import { createWaiting } from "./server/waiting.js";
import { createChat } from "./server/chat.js";

const ROOT = fileURLToPath(new URL(".", import.meta.url));
const PUBLIC = join(ROOT, "public");
const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};
const HEADERS = { "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store" };

function arg(name, fallback) {
  const argv = process.argv.slice(2);
  const at = argv.findIndex((a) => a === "--" + name || a.startsWith("--" + name + "="));
  if (at < 0) return fallback;
  const hit = argv[at];
  return hit.includes("=") ? hit.slice(hit.indexOf("=") + 1) : (argv[at + 1] ?? fallback);
}

const data = loadData(ROOT);
const stamp = (t) => formatAt(t, data.offsetMinutes);
const waiting = createWaiting(data, stamp);
const chat = createChat(data, stamp);
const dynamic = () => ({ ...waiting.view(), chat: chat.view() });

function send(res, status, body, type = "application/json; charset=utf-8") {
  const bytes = Buffer.isBuffer(body) ? body : Buffer.from(typeof body === "string" ? body : JSON.stringify(body), "utf8");
  res.writeHead(status, { ...HEADERS, "Content-Type": type, "Content-Length": bytes.length });
  res.end(bytes);
}

async function readJson(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > 64 * 1024) throw Object.assign(new Error("The request is too large."), { status: 413 });
    chunks.push(chunk);
  }
  const text = Buffer.concat(chunks).toString("utf8");
  if (!text) return {};
  try {
    return JSON.parse(text);
  } catch {
    throw Object.assign(new Error("The request is not JSON."), { status: 400 });
  }
}

async function api(req, res, path) {
  if (req.method === "GET" && path === "/api/health") return send(res, 200, { ok: true });
  if (req.method === "GET" && path === "/api/bootstrap") return send(res, 200, { data, dyn: dynamic() });
  if (req.method !== "POST") return send(res, req.method === "GET" ? 404 : 405, { ok: false, error: "Not a route of this service." });

  const body = await readJson(req);
  let out;
  if (path === "/api/waiting") out = waiting.act(body);
  else if (path === "/api/undo") out = waiting.undo(body.seq);
  else if (path === "/api/chat") out = chat.post(body.text);
  else if (path === "/api/chat/sample-reply") out = chat.sampleReply();
  else if (path === "/api/proposals") out = chat.card(body.id, body.action);
  else if (path === "/api/reset") {
    waiting.reset();
    chat.reset();
    out = { ok: true, reset: true };
  } else return send(res, 404, { ok: false, error: "Not a route of this service." });

  return send(res, out.ok ? 200 : 400, { ...out, dyn: dynamic() });
}

async function file(res, path) {
  let rel;
  try {
    rel = decodeURIComponent(path).replace(/^\/+/, "") || "index.html";
  } catch {
    return send(res, 400, { ok: false, error: "That path cannot be read." });
  }
  const target = resolve(PUBLIC, rel);
  if (target !== PUBLIC && !target.startsWith(PUBLIC + sep)) return send(res, 403, { ok: false, error: "Forbidden." });
  try {
    return send(res, 200, await readFile(target), TYPES[extname(target)] ?? "application/octet-stream");
  } catch {
    return send(res, 404, { ok: false, error: "Not found." });
  }
}

const server = createServer(async (req, res) => {
  try {
    const path = new URL(req.url, "http://localhost").pathname;
    if (path.startsWith("/api/")) return await api(req, res, path);
    if (req.method !== "GET" && req.method !== "HEAD") return send(res, 405, { ok: false, error: "Not a route of this service." });
    return await file(res, path);
  } catch (e) {
    return send(res, e.status ?? 500, { ok: false, error: e.message ?? "Something went wrong." });
  }
});

const port = Number(arg("port", process.env.PORT ?? 8788));
const host = arg("host", process.env.HOST ?? "127.0.0.1");
server.listen(port, host, () => {
  console.log("SIA console · concept");
  console.log("  page    http://" + host + ":" + port + "/");
  console.log("  as of   " + data.asOf + "  (export cut " + data.exportCut + ", moved " + data.shiftedByMinutes + " min)");
  console.log("  sample  " + data.sample.madeUp.join(", "));
  console.log("Nothing here runs a command or files an issue.");
});
