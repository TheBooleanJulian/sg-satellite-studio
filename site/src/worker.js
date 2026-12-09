// Videos live in R2 (binding MEDIA): they are larger than the 25 MiB static-asset limit.
// R2 answers byte ranges natively, which seeking and Safari/iOS playback need.
// Other /media/* files are static assets; Range requests on them go through the Cache API,
// because static assets reply to Range with a full 200. Everything outside /media/* is served
// by static assets without running this Worker.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname.endsWith(".mp4") && (request.method === "GET" || request.method === "HEAD")) {
      const res = await fromR2(request, env, decodeURIComponent(url.pathname.slice("/media/".length)));
      if (res) return res;
    }
    const range = request.headers.get("Range");
    if (request.method !== "GET" || !range) return withRanges(await env.ASSETS.fetch(request));
    const key = new Request(url.origin + url.pathname, { method: "GET" });
    const ranged = () => caches.default.match(new Request(key, { headers: { Range: range } }));
    let hit = await ranged();
    if (hit) return hit;
    const full = await env.ASSETS.fetch(key);
    if (full.status !== 200) return full;
    const res = new Response(full.body, full);
    res.headers.set("Cache-Control", "public, max-age=86400");
    res.headers.set("Accept-Ranges", "bytes");
    await caches.default.put(key, res);
    hit = await ranged();
    return hit ?? withRanges(await env.ASSETS.fetch(key)); // no Cache API on workers.dev
  },
};

async function fromR2(request, env, key) {
  const headers = new Headers({ "Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600" });
  if (request.method === "HEAD") {
    const head = await env.MEDIA.head(key);
    if (!head) return null;
    head.writeHttpMetadata(headers);
    headers.set("ETag", head.httpEtag);
    headers.set("Content-Length", String(head.size));
    return new Response(null, { headers });
  }
  let obj;
  try {
    obj = await env.MEDIA.get(key, { range: request.headers });
  } catch {
    return new Response("Range Not Satisfiable", { status: 416 });
  }
  if (!obj) return null;
  obj.writeHttpMetadata(headers);
  headers.set("ETag", obj.httpEtag);
  if (!request.headers.has("Range") || !obj.range) {
    headers.set("Content-Length", String(obj.size));
    return new Response(obj.body, { headers });
  }
  const r = obj.range;
  const suffix = r.suffix !== undefined;
  const start = suffix ? obj.size - r.suffix : r.offset ?? 0;
  const end = suffix ? obj.size - 1 : r.length !== undefined ? start + r.length - 1 : obj.size - 1;
  headers.set("Content-Range", `bytes ${start}-${end}/${obj.size}`);
  headers.set("Content-Length", String(end - start + 1));
  return new Response(obj.body, { status: 206, headers });
}

function withRanges(res) {
  const out = new Response(res.body, res);
  out.headers.set("Accept-Ranges", "bytes");
  return out;
}
