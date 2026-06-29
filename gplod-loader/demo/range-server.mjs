// Minimal static file server with TRUE seeking range support — what S3/nginx/a CDN give you
// in production, and what the Vite dev server does NOT (it reads sequentially from byte 0, so a
// range near the end of a 26 GB file takes minutes).  fs.createReadStream({start,end}) seeks via
// pread, so any range is served in ~ms regardless of file size.
//
//   node range-server.mjs [public-dir] [port]
import http from "node:http";
import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(process.argv[2] || new URL("./public", import.meta.url).pathname);
const PORT = Number(process.argv[3] || 8787);
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "Range",
  "Access-Control-Expose-Headers": "Content-Range, Content-Length, Accept-Ranges",
};

const server = http.createServer((req, res) => {
  if (req.method === "OPTIONS") { res.writeHead(204, CORS); return res.end(); }
  const rel = decodeURIComponent(new URL(req.url, "http://x").pathname);
  const file = path.join(ROOT, rel);
  if (!file.startsWith(ROOT)) { res.writeHead(403, CORS); return res.end("forbidden"); }
  let st;
  try { st = fs.statSync(file); } catch { res.writeHead(404, CORS); return res.end("not found"); }
  if (!st.isFile()) { res.writeHead(404, CORS); return res.end("not a file"); }

  const total = st.size;
  const hdr = { ...CORS, "Accept-Ranges": "bytes", "Content-Type": "application/octet-stream" };
  const range = req.headers.range;
  if (range) {
    const m = /bytes=(\d*)-(\d*)/.exec(range) || [];
    let start, end;
    if (m[1] === "" && m[2] !== "") { start = Math.max(0, total - Number(m[2])); end = total - 1; }  // suffix
    else { start = Number(m[1] || 0); end = m[2] === "" || m[2] == null ? total - 1 : Number(m[2]); }
    if (!(start <= end) || start >= total) {
      res.writeHead(416, { ...hdr, "Content-Range": `bytes */${total}` }); return res.end();
    }
    end = Math.min(end, total - 1);
    res.writeHead(206, { ...hdr, "Content-Range": `bytes ${start}-${end}/${total}`, "Content-Length": end - start + 1 });
    if (req.method === "HEAD") return res.end();
    fs.createReadStream(file, { start, end }).pipe(res);
  } else {
    res.writeHead(200, { ...hdr, "Content-Length": total });
    if (req.method === "HEAD") return res.end();
    fs.createReadStream(file).pipe(res);
  }
});
// Idempotent: if one is already serving this port (e.g. `npm run dev` run twice), step aside.
server.on("error", (e) => {
  if (e.code === "EADDRINUSE") { console.log(`range server already running on :${PORT}`); process.exit(0); }
  throw e;
});
server.listen(PORT, () => console.log(`range server :${PORT}  root=${ROOT}`));
