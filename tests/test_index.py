import numpy as np
import pytest

from geoparquet_lod.index import framing, rtree_scale


@pytest.fixture
def boxes():
    rng = np.random.default_rng(7)
    n = 500
    cx = rng.uniform(0, 1000, n)
    cy = rng.uniform(0, 1000, n)
    bounds = np.column_stack([cx - 1, cy - 1, cx + 1, cy + 1])
    vmin = rng.choice([1.0, 10000.0], n)
    vmax = rng.choice([10000.0, 100000.0, 1e12], n)
    vmax = np.maximum(vmax, vmin + 1)
    scales = np.column_stack([vmin, vmax])
    return bounds, scales


@pytest.mark.parametrize("node_size", [4, 8, 16])
def test_serialize_parse_roundtrip(boxes, node_size):
    bounds, scales = boxes
    payload, params = rtree_scale.build_payload(bounds, scales, node_size=node_size)
    tree = rtree_scale.parse(payload)
    assert tree.num_items == len(bounds)
    assert tree.node_size == node_size
    np.testing.assert_allclose(tree.levels[0][:, 0:4], bounds)
    np.testing.assert_allclose(tree.levels[0][:, 4:6], scales)


@pytest.mark.parametrize("node_size", [4, 8, 16])
def test_query_matches_brute_force(boxes, node_size):
    bounds, scales = boxes
    payload, _ = rtree_scale.build_payload(bounds, scales, node_size=node_size)
    tree = rtree_scale.parse(payload)
    rng = np.random.default_rng(11)
    for _ in range(30):
        x0, x1 = sorted(rng.uniform(0, 1000, 2))
        y0, y1 = sorted(rng.uniform(0, 1000, 2))
        s = float(rng.choice([1.0, 5000.0, 50000.0, 5e11]))
        box = (x0, y0, x1, y1)
        assert rtree_scale.query(tree, box, s) == rtree_scale.brute_force(bounds, scales, box, s)


def test_float32_index(boxes):
    bounds, scales = boxes
    payload, params = rtree_scale.build_payload(bounds, scales, node_size=8,
                                                coord_type="float32", scale_type="float32")
    tree = rtree_scale.parse(payload)
    assert tree.coord_type == 1 and tree.scale_type == 1
    # float32 round-trips coordinates to display precision
    np.testing.assert_allclose(tree.levels[0][:, 0:4], bounds, rtol=1e-5)


def test_blob_framing_roundtrip():
    payload = b"hello-payload" * 10
    blob = framing.make_blob("rtree_scale", payload)
    assert blob[:4] == b"GPLD"
    kind, parsed = framing.parse_blob(blob)
    assert kind == "rtree_scale"
    assert parsed == payload


def test_embed_extract_offsets():
    # minimal fake parquet: [body][footer][int32 footer_len][PAR1]
    import struct
    footer = b"FOOTERBYTES"
    body = b"x" * 100
    parquet = body + footer + struct.pack("<i", len(footer)) + b"PAR1"
    b0 = framing.make_blob("hilbert_rtree", b"AAA")
    b1 = framing.make_blob("rtree_scale", b"BBBB")
    new_bytes, descs = framing.embed_blobs(parquet, [b0, b1])
    assert framing.extract_blob(new_bytes, descs[0]["footer_offset"], descs[0]["length"]) == b0
    assert framing.extract_blob(new_bytes, descs[1]["footer_offset"], descs[1]["length"]) == b1
    # footer still locatable and intact
    assert new_bytes.endswith(b"PAR1")
