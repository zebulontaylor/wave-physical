"""Read all selected samples in the binary ngspice output."""

from array import array
from hashlib import sha256
from math import isfinite


def read_raw(path, stop_ps):
    """Return sample times in ps and named traces. The raw file is native endian."""
    with path.open("rb") as f:
        header = {}
        for row in f:
            key, value = row.decode("ascii").strip().split(":", 1)
            header[key] = value.strip()
            if key == "Variables":
                break
        count, points = int(header["No. Variables"]), int(header["No. Points"])
        if header["Flags"] != "real" or header["Plotname"] != "Transient Analysis":
            raise ValueError(f"unexpected plot in {path}")
        cols = []
        for j in range(count):
            index, var, kind = f.readline().decode("ascii").split()
            if int(index) != j or kind != ("current" if var == "i(vdd)" else "voltage" if j else "time"):
                raise ValueError(f"bad variable {var} in {path}")
            cols.append(var if kind == "current" else var.removeprefix("v(").removesuffix(")"))
        if len(set(cols)) != count or cols[0] != "time" or f.readline() != b"Binary:\n":
            raise ValueError(f"bad binary header in {path}")
        data = array("d")
        data.fromfile(f, count*points)
        if f.read(1) or not all(map(isfinite, data)):
            raise ValueError(f"unexpected payload in {path}")
    time = [1e12*t for t in data[::count]]
    if (len(time) < 2 or time[0] != 0 or abs(time[-1] - stop_ps) > .001 or
            any(y <= x for x, y in zip(time, time[1:]))):
        raise ValueError(f"bad transient time span in {path}")
    return time, {var:data[j::count] for j, var in enumerate(cols) if j}


def edges(time, voltage, threshold):
    """Interpolate every crossing, including those outside expected slots."""
    rise, fall = [], []
    peaks = []
    high = voltage[0] >= threshold
    peak = voltage[0]
    for i, v in enumerate(voltage):
        if (v >= threshold) != high:
            before = voltage[i-1]
            crossing = time[i-1]+(time[i]-time[i-1])*(threshold-before)/(v-before)
            if high:
                peaks.append(round(peak, 5))
                fall.append(round(crossing, 3))
            else:
                rise.append(round(crossing, 3))
            high = not high
            peak = v
        elif v > peak:
            peak = v
    return dict(rise_ps=rise, fall_ps=fall, peak_v=peaks)


def rising(trace):
    return trace["rise_ps"]


def widths(trace):
    return [round(b-a, 3) for a, b in zip(trace["rise_ps"], trace["fall_ps"], strict=True)]


def events(pair, traces):
    """Read both polarities before associating an event with a launch."""
    result = []
    for value, pin in zip((1, 0), pair, strict=True):
        trace = traces[pin]
        for t, width in zip(rising(trace), widths(trace), strict=True):
            result.append((t, width, value))
    return sorted(result)


def payload_sha256(path):
    """Exclude ngspice's date and execution environment from the sample hash."""
    h = sha256()
    with path.open('rb') as f:
        for line in f:
            if line.startswith(b"Variables:"):
                break
        for data in iter(lambda: f.read(1024*1024), b""):
            h.update(data)
    return h.hexdigest()
