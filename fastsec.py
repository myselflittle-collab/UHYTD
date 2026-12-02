"""
Fast section downloads.

YouTube's DASH MP4 / M4A files start with a 'sidx' index: which byte range holds which seconds.
We read that index, then download only the bytes for the wanted time range in parallel chunks
(the same way full downloads go fast), and glue  init + fragments  into a playable file.
ffmpeg's own section download reads YouTube over a single connection, which YouTube throttles
to ~1 MB/s — this is several times faster.

Raises Unsupported when a format has no usable index (e.g. WebM) so callers can fall back.
"""
import concurrent.futures as cf
import os
import struct
import subprocess
import threading

from yt_dlp.networking import Request


class Unsupported(Exception):
    pass


CHUNK = 4 * 1024 * 1024
WORKERS = 6


def _boxes(buf: bytes, off: int = 0):
    """Top-level MP4 boxes: (type, offset, size, header_len). Stops at the end of the buffer."""
    n = len(buf)
    while off + 8 <= n:
        size, typ = struct.unpack(">I4s", buf[off:off + 8])
        hdr = 8
        if size == 1:
            if off + 16 > n:
                return
            size = struct.unpack(">Q", buf[off + 8:off + 16])[0]
            hdr = 16
        if size < hdr:
            return
        yield typ.decode("latin1"), off, size, hdr
        off += size


def _parse_sidx(buf: bytes, off: int, size: int, hdr: int):
    p = off + hdr
    ver = buf[p]
    p += 4                       # version + flags
    p += 4                       # reference_ID
    timescale = struct.unpack(">I", buf[p:p + 4])[0]
    p += 4
    if ver == 0:
        ept, first = struct.unpack(">II", buf[p:p + 8])
        p += 8
    else:
        ept, first = struct.unpack(">QQ", buf[p:p + 16])
        p += 16
    p += 2                       # reserved
    count = struct.unpack(">H", buf[p:p + 2])[0]
    p += 2
    segs, t, byte = [], ept, off + size + first
    for _ in range(count):
        a, dur, _sap = struct.unpack(">III", buf[p:p + 12])
        p += 12
        if a & 0x80000000:       # points to another sidx — not used by YouTube
            raise Unsupported("nested sidx")
        rsize = a & 0x7FFFFFFF
        segs.append((t / timescale, (t + dur) / timescale, byte, byte + rsize - 1))
        t += dur
        byte += rsize
    return segs


def _get(ydl, url, headers, a, b) -> bytes:
    req = Request(url, headers={**(headers or {}), "Range": f"bytes={a}-{b}"})
    last = None
    for _ in range(4):
        try:
            with ydl.urlopen(req) as r:
                data = r.read()
            if len(data) == b - a + 1:
                return data
            last = Exception(f"short read {len(data)} of {b - a + 1}")
        except Exception as e:
            last = e
    raise last


def fetch_section(ydl, fmt: dict, A: float, B: float, out_path: str, progress=None, pad: float = 0.0):
    """Download the fragments of `fmt` covering [A-pad, B+pad]. Returns (t0, t1) actually covered.
    The written file starts exactly at a fragment (= keyframe) boundary t0."""
    if fmt.get("protocol") not in ("https", "http") or fmt.get("ext") not in ("mp4", "m4a"):
        raise Unsupported(f"{fmt.get('ext')}/{fmt.get('protocol')}")
    url, headers = fmt["url"], fmt.get("http_headers") or {}

    buf = _get(ydl, url, headers, 0, 256 * 1024 - 1)
    sidx = None
    for _ in range(4):
        found_moov = False
        for typ, off, size, hdr in _boxes(buf):
            if typ == "moov":
                found_moov = True
            if typ == "sidx":
                if off + size > len(buf):
                    buf += _get(ydl, url, headers, len(buf), off + size - 1)
                sidx = (off, size, hdr)
                break
            if typ in ("moof", "mdat"):
                raise Unsupported("no sidx before media")
            if off + size > len(buf) and typ in ("moov", "ftyp", "free", "styp"):
                buf += _get(ydl, url, headers, len(buf), off + size + 64 * 1024)
                break
        if sidx or not found_moov and len(buf) > 4 * 1024 * 1024:
            break
    if not sidx:
        raise Unsupported("no sidx index")

    segs = _parse_sidx(buf, *sidx)
    init = buf[:sidx[0]]                     # ftyp + moov (everything before the index)
    idx = [i for i, s in enumerate(segs) if s[1] > A - pad and s[0] < B + pad]
    if not idx:
        raise Unsupported("range outside index")
    want = segs[max(0, idx[0] - 1): idx[-1] + 1]   # one extra fragment before: safe start on a keyframe
    t0, t1 = want[0][0], want[-1][1]
    lo, hi = want[0][2], want[-1][3]

    total = hi - lo + 1
    done = [0]
    lock = threading.Lock()
    parts = [(a, min(a + CHUNK - 1, hi)) for a in range(lo, hi + 1, CHUNK)]

    def job(rng):
        data = _get(ydl, url, headers, *rng)
        with lock:
            done[0] += len(data)
            if progress:
                progress(done[0], total)
        return rng[0], data

    raw = out_path + ".frag"
    with open(raw, "wb") as f:
        f.write(init)
        with cf.ThreadPoolExecutor(WORKERS) as ex:
            results = dict(ex.map(job, parts))
        for a, _b in parts:
            f.write(results[a])
    # repack into a normal MP4 that starts at 0 (ffmpeg seeks badly inside index-less fragments)
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", raw, "-map", "0", "-c", "copy",
                        "-output_ts_offset", "0", "-avoid_negative_ts", "make_zero", out_path],
                       capture_output=True, text=True)
    os.remove(raw)
    if r.returncode:
        raise Unsupported("repack failed: " + r.stderr[-200:])
    return t0, t1


def section_files(ydl, info: dict, A: float, B: float, tmp: str, progress=None, pad: float = 0.0):
    """Fetch every requested format (video and/or audio) of `info` for [A, B].
    Returns list of (path, t0, kind) with kind 'v' or 'a'."""
    fmts = info.get("requested_formats") or [info]
    sizes = {}

    def prog_for(i):
        def p(d, t):
            sizes[i] = (d, t)
            if progress:
                progress(sum(x[0] for x in sizes.values()), sum(x[1] for x in sizes.values()))
        return p

    out = []
    with cf.ThreadPoolExecutor(2) as ex:
        futs = []
        for i, f in enumerate(fmts):
            kind = "a" if (f.get("vcodec") == "none" or f.get("ext") == "m4a") else "v"
            path = os.path.join(tmp, f"part{i}.{f.get('ext')}")
            futs.append((path, kind, ex.submit(fetch_section, ydl, f, A, B, path, prog_for(i), pad)))
        for path, kind, fut in futs:
            t0, _t1 = fut.result()
            out.append((path, t0, kind))
    return out


def cut(parts, A: float, B: float, out_path: str, exact: bool, video_args: list[str]):
    """Combine the fetched parts into [A, B]. Fast = stream copy (players start exactly at A);
    exact = re-encode video so even editors see the exact first frame."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    for path, t0, _k in parts:
        cmd += ["-ss", f"{max(0.0, A - t0):.6f}", "-i", path]
    cmd += ["-t", f"{B - A:.6f}"]
    for i, (_p, _t, k) in enumerate(parts):
        cmd += ["-map", f"{i}:{'v' if k == 'v' else 'a'}:0"]
    has_v = any(k == "v" for _p, _t, k in parts)
    if exact and has_v:
        cmd += [*video_args, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-c", "copy"]
    cmd += ["-movflags", "+faststart", out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode or not os.path.exists(out_path):
        raise RuntimeError("ffmpeg failed: " + r.stderr[-300:])


def merge_uncut(parts, out_path: str) -> float:
    """Put the fetched video (+audio) into one file without cutting. Returns the video's start time."""
    v = [p for p in parts if p[2] == "v"]
    a = [p for p in parts if p[2] == "a"]
    base = (v or a)[0][1]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    for path, t0, _k in (v[:1] + a[:1]):
        cmd += ["-itsoffset", f"{t0 - base:.6f}", "-i", path]
    for i in range(len(v[:1] + a[:1])):
        cmd += ["-map", f"{i}"]
    cmd += ["-c", "copy", out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("ffmpeg failed: " + r.stderr[-300:])
    return base
