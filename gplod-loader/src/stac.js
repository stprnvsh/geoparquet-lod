// STAC routing: resolve the GeoParquet-LOD shards whose footprint intersects a viewport.
// Supports a STAC API ( /search ) and a static STAC catalog / ItemCollection JSON.

const PARQUET_RE = /\.(geo)?parquet($|\?)/i;

function isParquetAsset(asset) {
  if (!asset?.href) return false;
  return (
    (asset.type || "").includes("parquet") ||
    PARQUET_RE.test(asset.href) ||
    (asset.roles || []).some((r) => r === "data" || r === "geoparquet")
  );
}

function assetFromItem(item, assetKeys) {
  for (const key of assetKeys) {
    const a = item.assets?.[key];
    if (a && isParquetAsset(a)) {
      return { id: item.id, href: a.href, type: a.type, bbox: item.bbox, properties: item.properties };
    }
  }
  // fall back: any parquet asset
  for (const a of Object.values(item.assets || {})) {
    if (isParquetAsset(a)) return { id: item.id, href: a.href, type: a.type, bbox: item.bbox };
  }
  return null;
}

/** Query a STAC API for GeoParquet assets intersecting `bbox`, following `next` links. */
export async function* searchGeoParquet(stacRoot, opts) {
  const { collection, bbox, datetime, limit = 100, assetKeys = ["data", "geoparquet", "parquet"] } = opts;
  let url = `${stacRoot.replace(/\/$/, "")}/search`;
  let method = "POST";
  let body = { collections: collection ? [collection] : undefined, bbox, limit, datetime };
  while (url) {
    const init = method === "GET"
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const resp = await fetch(url, init);
    if (!resp.ok) throw new Error(`STAC search ${resp.status}`);
    const fc = await resp.json();
    for (const item of fc.features || []) {
      const a = assetFromItem(item, assetKeys);
      if (a) yield a;
    }
    // Honor the STAC API pagination spec: next may be GET (token in href) or POST,
    // and may ask to merge its body into the prior request rather than replace it.
    const next = (fc.links || []).find((l) => l.rel === "next");
    if (next) {
      url = next.href;
      method = (next.method || "GET").toUpperCase();
      body = next.merge ? { ...body, ...(next.body || {}) } : (next.body || {});
    } else {
      url = null;
    }
  }
}

/**
 * Parse an **inline** STAC ItemCollection / FeatureCollection (or a single Feature) into shards.
 * `catalog` may be a URL string or a parsed object.  Returns [{ id, url, bbox }].
 *
 * Note: a link-based STAC *Catalog* (items referenced via `rel:"item"`/`"child"` links rather
 * than inline `features`) is not crawled here — use a STAC API (`searchGeoParquet`) or pass an
 * already-resolved ItemCollection.  A `type:"Catalog"` input with no inline items warns.
 */
export async function loadCatalogShards(catalog, { baseUrl, assetKeys = ["data", "geoparquet", "parquet"], resolve } = {}) {
  let obj = catalog;
  let base = baseUrl;
  if (typeof catalog === "string") {
    base = base || catalog;
    const resp = await fetch(catalog);
    if (!resp.ok) throw new Error(`catalog fetch ${resp.status}`);
    obj = await resp.json();
  }
  const items = obj.features || obj.items || (obj.type === "Feature" ? [obj] : []);
  if (items.length === 0 && (obj.type === "Catalog" || (obj.links || []).some((l) => l.rel === "item" || l.rel === "child"))) {
    console.warn("[gplod] loadCatalogShards: link-based STAC Catalog not crawled (no inline items). Use searchGeoParquet against a STAC API, or pass an ItemCollection.");
  }
  const resolveHref = resolve || ((href) => (base ? new URL(href, base).toString() : href));
  const shards = [];
  for (const item of items) {
    const a = assetFromItem(item, assetKeys);
    if (a) shards.push({ id: a.id, url: resolveHref(a.href), bbox: a.bbox || item.bbox });
  }
  return shards;
}

export function bboxIntersects(a, qminx, qminy, qmaxx, qmaxy) {
  // a = [minx, miny, maxx, maxy]
  if (!a) return true; // unknown footprint -> always consider
  return a[2] >= qminx && a[0] <= qmaxx && a[3] >= qminy && a[1] <= qmaxy;
}

/** Filter shard descriptors to those whose footprint intersects the query bbox. */
export function shardsForBbox(shards, [qminx, qminy, qmaxx, qmaxy]) {
  return shards.filter((s) => bboxIntersects(s.bbox, qminx, qminy, qmaxx, qmaxy));
}
