// Videos live in R2 (binding MEDIA): they are larger than the 25 MiB static-asset limit.
// R2 answers byte ranges natively, which seeking and Safari/iOS playback need. A video over
// wrangler's 300 MB upload limit is stored as parts <key>.partNNN plus <key>.parts.json; this
// Worker joins the parts a range needs, so the page still sees one file.
// Other /media/* files are static assets; Range requests on them go through the Cache API,
// because static assets reply to Range with a full 200. Everything outside /media/* is served
// by static assets without running this Worker.
export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname.endsWith(".mp4") && (request.method === "GET" || request.method === "HEAD")) {
      const res = await fromR2(request, env, decodeURIComponent(url.pathname.slice("/media/".length)));
      if (res) return res;
      const joined = await fromParts(request, env, ctx, decodeURIComponent(url.pathname.slice("/media/".length)));
      if (joined) return joined;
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

async function fromParts(request, env, ctx, key) {
  const idx = await env.MEDIA.get(`${key}.parts.json`);
  if (!idx) return null;
  const { size, part, type } = await idx.json();
  let start = 0;
  let end = size - 1;
  const range = request.headers.get("Range");
  const m = range && /^bytes=(\d*)-(\d*)$/.exec(range.trim());
  if (range && !m) return new Response("Range Not Satisfiable", { status: 416, headers: { "Content-Range": `bytes */${size}` } });
  if (m) {
    if (m[1] === "") start = Math.max(0, size - Number(m[2]));
    else {
      start = Number(m[1]);
      if (m[2] !== "") end = Math.min(Number(m[2]), size - 1);
    }
    if (start >= size || start > end) {
      return new Response("Range Not Satisfiable", { status: 416, headers: { "Content-Range": `bytes */${size}` } });
    }
  }
  const length = end - start + 1;
  const headers = new Headers({
    "Accept-Ranges": "bytes",
    "Cache-Control": "public, max-age=3600",
    "Content-Type": type || "video/mp4",
    "Content-Length": String(length),
    ETag: idx.httpEtag,
  });
  if (m) headers.set("Content-Range", `bytes ${start}-${end}/${size}`);
  const status = m ? 206 : 200;
  if (request.method === "HEAD") return new Response(null, { status, headers });
  const { readable, writable } = new FixedLengthStream(length);
  const pump = (async () => {
    try {
      for (let pos = start; pos <= end; ) {
        const i = Math.floor(pos / part);
        const offset = pos - i * part;
        const n = Math.min(part - offset, end - pos + 1);
        const obj = await env.MEDIA.get(`${key}.part${String(i).padStart(3, "0")}`, { range: { offset, length: n } });
        if (!obj) throw new Error(`missing part ${i}`);
        await obj.body.pipeTo(writable, { preventClose: true });
        pos += n;
      }
      await writable.close();
    } catch (e) {
      await writable.abort(e).catch(() => {}); // the viewer seeked or left
    }
  })();
  ctx.waitUntil(pump);
  return new Response(readable, { status, headers });
}

function withRanges(res) {
  const out = new Response(res.body, res);
  out.headers.set("Accept-Ranges", "bytes");
  return out;
}
