// Range requests for /media/* (video seeking, and Safari/iOS playback, need 206 responses).
// Workers static assets answer Range with a full 200, so media goes through the Cache API,
// which serves byte ranges of a cached response natively: no bytes are copied in JS.
// Everything else is served by static assets without running this Worker.
export default {
  async fetch(request, env) {
    const range = request.headers.get("Range");
    if (request.method !== "GET" || !range) return withRanges(await env.ASSETS.fetch(request));
    const url = new URL(request.url);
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

function withRanges(res) {
  const out = new Response(res.body, res);
  out.headers.set("Accept-Ranges", "bytes");
  return out;
}
