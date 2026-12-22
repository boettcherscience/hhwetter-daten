import io, urllib.request, re, h5py, numpy as np
base = "https://opendata.dwd.de/weather/radar/composite/hymecng/"
lst = urllib.request.urlopen(base, timeout=60).read().decode()
names = re.findall(r'href="([^"]+)"', lst)
print("hymec dateien", names[-6:])
name = [n for n in names if "LATEST" in n] or names[-1:]
raw = urllib.request.urlopen(base + name[0], timeout=60).read()
print("hymec groesse", len(raw), name[0])
import tarfile
if raw[:2] != b"\x89H" and not raw[:8].startswith(b"\x89HDF"):
    try:
        tf = tarfile.open(fileobj=io.BytesIO(raw)); print("hymec tar", [m.name for m in tf.getmembers()][:5]); raw = tf.extractfile(tf.getmembers()[0]).read()
    except Exception as e: print("hymec kein tar", e)
f = h5py.File(io.BytesIO(raw), "r")
def p(n, o):
    a = {k: (v.decode() if isinstance(v, bytes) else v) for k, v in o.attrs.items()}
    if a: print("hymec", n, a)
    if isinstance(o, h5py.Dataset): print("hymec", n, o.shape, o.dtype)
f.visititems(p)
for k in f: 
    a = {kk: (v.decode() if isinstance(v, bytes) else v) for kk, v in f[k].attrs.items()}
    print("hymec top", k, a)
d = f["dataset1/data1/data"][()]
u, c = np.unique(d, return_counts=True); print("hymec werte", list(zip(u.tolist()[:30], c.tolist()[:30])))
print("hymec legend", [(k.decode(), v.decode()) for k, v in f["dataset1/data1/legend"][()]])
