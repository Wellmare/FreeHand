#!/usr/bin/env python3
"""Gateway prices for freehand.

  python3 ~/.freehand/gateway_prices.py sync      # fetch GET {gateway}/models pricing -> models.json
  python3 ~/.freehand/gateway_prices.py install   # (re)install the hook into freehand's venv + sync
  python3 ~/.freehand/gateway_prices.py show [model]

Prices are written into $FREEHAND_HOME/models.json as entries with "pricing_source": "gateway".
The hook (a .pth in freehand's venv) makes those prices win over freehand's built-in PRICING table
and refreshes them in the background once a day.
The gateway's "discount_rate" is ignored (list prices).
"""
import json, os, re, sys, time, urllib.request
from pathlib import Path

HOME = Path(os.environ.get("FREEHAND_HOME") or Path.home() / ".freehand")
TTL = 24 * 3600


def norm(name: str) -> str:
    s = str(name or "").split("@", 1)[0].rsplit("/", 1)[-1]
    s = re.sub(r"\[.*?\]$", "", s).split(":", 1)[0].lower()
    return s.replace(".", "-").replace("_", "-")


def aliases(mid: str) -> set:
    org, _, name = mid.rpartition("/")
    keys = {mid, name, name.lower(), norm(mid)}
    if org.lower() == "anthropic" and not name.lower().startswith("claude-"):
        keys |= {"claude-" + norm(mid), "claude-" + name.lower()}
    return keys


def per_token(p: dict, discount: float) -> dict:
    k = (1.0 - discount) / 1e6
    out = {"input": p["input"] * k, "output": p["output"] * k,
           "cached_input": float(p.get("cache_read", p["input"])) * k}
    if isinstance(p.get("cache_write"), (int, float)):
        out["cache_write"] = p["cache_write"] * k
    return out


def convert(p: dict) -> dict | None:
    if not isinstance(p, dict) or not isinstance(p.get("input"), (int, float)) or not isinstance(p.get("output"), (int, float)):
        return None
    disc = 0.0   # gateway "discount_rate" is ignored: list prices only
    pr = per_token(p, disc)
    tiers = [t for t in p.get("tiers") or [] if isinstance(t, dict) and isinstance(t.get("input"), (int, float))]
    if tiers:
        t = min(tiers, key=lambda t: t.get("min_prompt_tokens") or 0)
        pr["long"] = per_token({**p, **t}, disc)
        pr["long_above"] = int(t.get("min_prompt_tokens") or 0) - 1
    if disc:
        pr["discount_rate"] = disc
    return pr


def settings() -> dict:
    try:
        return json.loads((HOME / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sync(timeout: float = 20) -> int:
    gw = settings().get("gateway") or {}
    base = gw.get("api_base")
    if not base:
        raise SystemExit("no gateway.api_base in config.json")
    key = os.environ.get(gw.get("api_key_env") or "", "")
    req = urllib.request.Request(base.rstrip("/") + "/models",
                                 headers={"Accept": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read()).get("data") or []
    entries = {}
    for m in data:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        pr = convert(m.get("pricing"))
        if not pr:
            continue
        for k in aliases(m["id"]):
            entries[k] = {"pricing": pr, "pricing_source": "gateway", "gateway_model": m["id"]}
    path = HOME / "models.json"
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    known = cache.get("models") if isinstance(cache.get("models"), dict) else {}
    for k, v in list(known.items()):          # drop stale gateway prices
        if isinstance(v, dict) and v.get("pricing_source") == "gateway":
            v = {x: y for x, y in v.items() if x not in ("pricing", "pricing_source", "gateway_model")}
            known[k] = v
    for k, e in entries.items():
        known[k] = {**(known.get(k) if isinstance(known.get(k), dict) else {}), **e}
    cache["models"] = known
    cache["gateway_prices_synced"] = time.time()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return len({e["gateway_model"] for e in entries.values()})


def install() -> Path:
    import freehand  # run with freehand's python, or found via the uv tool dir below
    sp = Path(freehand.__file__).resolve().parent.parent
    (sp / "_fh_gateway_prices.py").write_text(HOOK, encoding="utf-8")
    (sp / "_fh_gateway_prices.pth").write_text("import _fh_gateway_prices\n", encoding="utf-8")
    return sp


HOOK = r'''
"""Installed by ~/.freehand/gateway_prices.py: gateway prices from models.json win over freehand's built-in table."""
import json, os, re, sys, threading, time
from pathlib import Path


def _home():
    return Path(os.environ.get("FREEHAND_HOME") or Path.home() / ".freehand")


def _norm(name):
    s = str(name or "").split("@", 1)[0].rsplit("/", 1)[-1]
    s = re.sub(r"\[.*?\]$", "", s).split(":", 1)[0].lower()
    return s.replace(".", "-").replace("_", "-")


_cache = {"mtime": None, "index": {}}


def _index():
    p = _home() / "models.json"
    try:
        mt = p.stat().st_mtime
    except OSError:
        return {}
    if mt != _cache["mtime"]:
        try:
            models = json.loads(p.read_text(encoding="utf-8")).get("models") or {}
        except (OSError, ValueError):
            models = {}
        idx = {}
        for k, v in models.items():
            if isinstance(v, dict) and v.get("pricing_source") == "gateway" and isinstance(v.get("pricing"), dict):
                idx[k] = v["pricing"]
                idx.setdefault(_norm(k), v["pricing"])
        _cache.update(mtime=mt, index=idx)
    return _cache["index"]


def gateway_price(model):
    idx = _index()
    return idx.get(model) or idx.get(str(model).lower()) or idx.get(_norm(model))


class GatewayPricing(dict):
    def get(self, key, default=None):
        pr = gateway_price(key)
        return pr if pr else dict.get(self, key, default)


def _refresh_if_stale():
    try:
        p = _home() / "models.json"
        synced = float(json.loads(p.read_text(encoding="utf-8")).get("gateway_prices_synced") or 0)
    except (OSError, ValueError):
        synced = 0
    if time.time() - synced < 24 * 3600:
        return
    script = _home() / "gateway_prices.py"
    if not script.exists():
        return
    def run():
        try:
            import runpy
            ns = runpy.run_path(str(script))
            ns["sync"](timeout=10)
        except BaseException:
            pass
    threading.Thread(target=run, daemon=True).start()


def _patch():
    import freehand.runtime.agent as agent
    if isinstance(agent.PRICING, GatewayPricing):
        return
    agent.PRICING = GatewayPricing(agent.PRICING)
    orig = agent.cached_pricing
    def cached_pricing(model):
        return gateway_price(model) or orig(model)
    agent.cached_pricing = cached_pricing
    if "freehand.stats" in sys.modules:
        st = sys.modules["freehand.stats"]
        st.PRICING, st.cached_pricing = agent.PRICING, cached_pricing


try:
    if os.path.basename(sys.argv[0] if sys.argv else "") == "freehand" or "freehand" in " ".join(sys.argv[:2]):
        _patch()
        _refresh_if_stale()
except Exception:
    pass
'''


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "sync"
    if cmd == "install":
        print("hook installed into", install())
        print("synced prices for", sync(), "gateway models")
    elif cmd == "sync":
        print("synced prices for", sync(), "gateway models into", HOME / "models.json")
    elif cmd == "show":
        models = json.loads((HOME / "models.json").read_text(encoding="utf-8")).get("models") or {}
        want = norm(argv[2]) if len(argv) > 2 else None
        seen = set()
        for k, v in sorted(models.items()):
            if isinstance(v, dict) and v.get("pricing_source") == "gateway" and v["gateway_model"] not in seen:
                if want and want not in {norm(a) for a in aliases(v["gateway_model"])}:
                    continue
                seen.add(v["gateway_model"])
                p = v["pricing"]
                print(f'{v["gateway_model"]:36} in {p["input"]*1e6:7.3f}  cached {p["cached_input"]*1e6:6.3f}  '
                      f'write {p.get("cache_write", p["input"])*1e6:7.3f}  out {p["output"]*1e6:7.3f} $/M'
                      + (f'  (discount {p["discount_rate"]:.0%})' if p.get("discount_rate") else "")
                      + (f'  >{p["long_above"]+1} tok: in {p["long"]["input"]*1e6:.3f} out {p["long"]["output"]*1e6:.3f}' if p.get("long") else ""))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
