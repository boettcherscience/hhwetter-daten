import io, urllib.request, h5py, numpy as np
for name, url in [("hx", "https://opendata.dwd.de/weather/radar/composite/hx/composite_hx_LATEST-hd5")]:
    raw = urllib.request.urlopen(url, timeout=60).read()
    f = h5py.File(io.BytesIO(raw), "r")
    def p(n, o):
        a = {k: (v.decode() if isinstance(v, bytes) else v) for k, v in o.attrs.items()}
        if a: print(name, n, a)
        if isinstance(o, h5py.Dataset): print(name, n, o.shape, o.dtype)
    f.visititems(p)
    print(name, "where", {k: (v.decode() if isinstance(v, bytes) else v) for k, v in f["where"].attrs.items()})
    print(name, "what", {k: (v.decode() if isinstance(v, bytes) else v) for k, v in f["what"].attrs.items()})
    d = f["dataset1/data1/data"][()]
    print(name, "min/max", d.min(), d.max(), "uniq", np.unique(d)[:10])
