/* eslint-disable @typescript-eslint/no-require-imports */
// Next standalone 多进程启动器：单 Node 进程 SSR 是单线程瓶颈，200 VU 压测会排队超时；
// 启动若干 worker 共享同一端口，提升首页并发吞吐（GWT-3）。
// 可通过 FRONTEND_WORKERS 调整进程数（默认 4，范围 1–16）。
const cluster = require("node:cluster");

function resolveWorkers() {
  const raw = Number(process.env.FRONTEND_WORKERS ?? "4");
  return Number.isInteger(raw) && raw >= 1 && raw <= 16 ? raw : 4;
}

const WORKERS = resolveWorkers();

if (cluster.isPrimary) {
  for (let i = 0; i < WORKERS; i += 1) {
    cluster.fork();
  }
  cluster.on("exit", (worker, code, signal) => {
    if (!worker.exitedAfterDisconnect) {
      console.error(
        `[frontend] worker pid=${worker.process.pid} exited code=${code} signal=${signal}; restarting`,
      );
      cluster.fork();
    }
  });
  const disconnectAll = () => {
    for (const worker of Object.values(cluster.workers ?? {})) {
      worker?.disconnect();
    }
  };
  process.on("SIGTERM", disconnectAll);
  process.on("SIGINT", disconnectAll);
} else {
  require("./server.js");
}