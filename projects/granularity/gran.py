"""Granularity of redundancy on top of the v2 (semcom) structured coder.

The protected unit varies, with the same source model, polar code, CRC32 and channels:

  msg      the whole message is one CRC-aided polar codeword in one physical block (v2 as is)
  spread   one codeword interleaved over b in {2, 4} physical blocks (PolarPhy blocks=b)
  seg      the source bit stream is cut into k in {2, 4} segments (the first one also
           carries a 16-bit length header), each its own codeword with its own CRC32 in
           its own block
  class    semantic field classes: critical fields (identity, state, command, room,
           object, ids) and tolerant fields (timestamps, positions, battery, continuous
           measurements) are source-coded separately and protected by their own codewords
           at rates r_c <= r_t (unequal error protection when r_c < r_t). A received
           critical block alone already delivers an actionable message.

A receiver never sees which block was lost: a block is identified only by its CRC.
"""

import json

import numpy as np
from sembench.core import TxBlock

from semcom.phy import PolarPhy
from semcom.sources import StructuredSource

TOLERANT = {"last_seen", "ts", "x", "y", "battery", "confidence", "gripper", "temperature",
            "linkquality", "TAVG", "TMAX", "TMIN", "SNWD"}
MARK = "~t"  # set in the critical part when a tolerant part exists
HEADER = 16


def split(value):
    """(critical value, {json pointer: tolerant leaf})."""
    tol = {}

    def walk(v, path):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                p = f"{path}/{k}"
                if k in TOLERANT and not isinstance(x, (dict, list)):
                    tol[p] = x
                else:
                    out[k] = walk(x, p)
            return out
        if isinstance(v, list):
            return [walk(x, f"{path}/{i}") for i, x in enumerate(v)]
        return v

    crit = walk(value, "")
    if tol and isinstance(crit, dict):
        crit[MARK] = 1
    return crit, tol


def merge(crit, tol):
    v = json.loads(json.dumps(crit))
    if isinstance(v, dict):
        v.pop(MARK, None)
    for path, x in tol.items():
        parts = path.split("/")[1:]
        cur = v
        for p in parts[:-1]:
            cur = cur[int(p)] if isinstance(cur, list) else cur[p]
        cur[parts[-1]] = x
    return v


def critical(value):
    c, _ = split(value)
    if isinstance(c, dict):
        c.pop(MARK, None)
    return c


class Sources:
    """Trained source models of one dataset: whole messages, critical and tolerant parts."""

    def __init__(self, train, prior):
        cfg = {"prior": prior}
        half = {"prior": prior // 2}
        self.full = StructuredSource(cfg)
        self.state_full = self.full.train(train)
        parts = [split(v) for v in train]
        self.crit = StructuredSource(half)
        self.tol = StructuredSource(half)
        st_c = self.crit.train([c for c, _ in parts])
        st_t = self.tol.train([t for _, t in parts if t] or [{}])
        self.state_class = st_c + st_t
        # receivers restore from the exported states only
        self.full = StructuredSource(cfg, self.state_full)
        self.crit = StructuredSource(half, st_c)
        self.tol = StructuredSource(half, st_t)


def tx(bits, m):
    return TxBlock(np.asarray(bits, np.uint8), kind="bits", bits_per_symbol=m)


def try_phy(phy, llr):
    try:
        return phy.decode([np.asarray(llr, float)])
    except Exception:
        return None


def try_src(src, bits):
    try:
        return src.decode(bits)
    except Exception:
        return None


class Variant:
    def __init__(self, spec, src):
        self.spec = spec
        self.src = src
        kind, m = spec["kind"], spec["m"]
        self.kind, self.m = kind, m
        if kind in ("msg", "spread"):
            self.phy = PolarPhy(spec["r"], m, spec.get("b", 1))
        elif kind == "seg":
            self.phy = PolarPhy(spec["r"], m, 1)
            self.k = spec["k"]
        elif kind == "class":
            self.pc = PolarPhy(spec["rc"], m, 1)
            self.pt = PolarPhy(spec["rt"], m, 1, salt=1)
        self.state_bits = 8 * len(src.state_class if kind == "class" else src.state_full)

    # ------------------------------------------------------------ sender
    def encode(self, value):
        m = self.m
        if self.kind in ("msg", "spread"):
            return [tx(b, m) for b in self.phy.encode(self.src.full.encode(value))]
        if self.kind == "seg":
            s = np.asarray(self.src.full.encode(value), np.uint8)
            if len(s) >= 1 << HEADER:
                raise ValueError("message too long for the segment header")
            head = np.array([(len(s) >> (HEADER - 1 - i)) & 1 for i in range(HEADER)], np.uint8)
            parts = self.parts(s, len(s))
            parts[0] = np.concatenate([head, parts[0]])  # the header never straddles segments
            return [tx(self.phy.encode(p)[0], m) for p in parts]
        crit, tol = split(value)
        out = [tx(self.pc.encode(self.src.crit.encode(crit))[0], m)]
        if tol:
            out.append(tx(self.pt.encode(self.src.tol.encode(tol))[0], m))
        return out

    def parts(self, bits, total):
        sizes = [total // self.k + (i < total % self.k) for i in range(self.k)]
        out, off = [], 0
        for n in sizes:
            out.append(bits[off : off + n] if bits is not None else n)
            off += n
        return out

    # ------------------------------------------------------------ receiver
    def decode(self, obs):
        """observations (lost blocks absent) -> (whole value or None, critical value or None)."""
        llrs = [np.asarray(o.values, float) for o in obs]
        if self.kind in ("msg", "spread"):
            if not llrs:
                return None, None
            try:
                bits = self.phy.decode(llrs)
            except Exception:
                bits = None
            v = None if bits is None else try_src(self.src.full, bits)
            return v, (None if v is None else critical(v))
        if self.kind == "seg":
            if len(llrs) != self.k:
                return None, None
            dec = [try_phy(self.phy, l) for l in llrs]
            if any(d is None for d in dec) or len(dec[0]) < HEADER:
                return None, None
            n = int("".join(map(str, dec[0][:HEADER])), 2)
            sizes = self.parts(None, n)
            dec[0] = dec[0][HEADER:]
            if any(len(d) < s for d, s in zip(dec, sizes)):
                return None, None
            # the arithmetic decoder may read past the end: zero tail, as after a codeword
            bits = np.concatenate([d[:s] for d, s in zip(dec, sizes)] + [np.zeros(64, np.uint8)])
            v = try_src(self.src.full, bits)
            return v, (None if v is None else critical(v))
        crit = tol = None
        for l in llrs:
            if crit is None:
                b = try_phy(self.pc, l)
                if b is not None:
                    c = try_src(self.src.crit, b)
                    if isinstance(c, dict) or c is not None:
                        crit = c
                        continue
            if tol is None:
                b = try_phy(self.pt, l)
                if b is not None:
                    t = try_src(self.src.tol, b)
                    if isinstance(t, dict):
                        tol = t
        if crit is None:
            return None, None
        c = json.loads(json.dumps(crit))
        if isinstance(c, dict):
            needs = c.pop(MARK, None) is not None
        else:
            needs = False
        if not needs:
            return c, c
        if tol is None:
            return None, c
        try:
            return merge(crit, tol), c
        except Exception:
            return None, c


RATES = (0.1, 0.17, 0.25, 0.33, 0.5, 0.67, 0.8)
UEP_RT = (0.5, 0.67, 0.8)


def specs(ms=(1, 4), rates=RATES):
    out = []
    for m in ms:
        for r in rates:
            out.append({"kind": "msg", "m": m, "r": r, "b": 1})
            for b in (2, 4):
                out.append({"kind": "spread", "m": m, "r": r, "b": b})
            for k in (2, 4):
                out.append({"kind": "seg", "m": m, "r": r, "k": k})
        for r in rates:
            out.append({"kind": "class", "m": m, "rc": r, "rt": r})
    # unequal protection: a strong critical codeword with a cheap tolerant one (BPSK/QPSK)
    for rt in UEP_RT:
        for rc in rates:
            if rc < rt:
                out.append({"kind": "class", "m": 1, "rc": rc, "rt": rt})
    return out


def spec_id(s):
    if s["kind"] == "class":
        return f"class-m{s['m']}-rc{s['rc']}-rt{s['rt']}"
    extra = f"-b{s['b']}" if s["kind"] in ("msg", "spread") else f"-k{s['k']}"
    return f"{s['kind']}-m{s['m']}-r{s['r']}{extra}"
