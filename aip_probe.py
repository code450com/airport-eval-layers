"""One-off probe for new eAIP sources: fetch start pages, follow links whose URL matches a pattern, save what each
answers (status, final URL, first 200 KB) to out_eaip/probe/. Run by eaip.yml with probe=2; result goes to branch eaip-probe."""
import json, os, re, sys, time
import requests
from urllib.parse import urljoin

UA = {"User-Agent": "Code450-AirportEval-layers/1.0 (github.com/code450com/airport-eval-layers)"}
OUT = os.environ.get("EAIP_OUT", "out_eaip")
START = [u for u in (os.environ.get("PROBE_URLS") or "").split("|") if u.strip()]
FOLLOW = re.compile(os.environ.get("PROBE_FOLLOW") or r"eaip|eAIP|AIRAC|menu|toc|frameset|AD.?2|index|PAC|CAR|RUN", re.I)
MAXN = int(os.environ.get("PROBE_MAX") or "120")
S = requests.Session(); S.headers.update(UA)


def main():
    os.makedirs(f"{OUT}/probe", exist_ok=True)
    seen, todo, log = set(), [(u.strip(), 0) for u in START], []
    while todo and len(seen) < MAXN:
        u, depth = todo.pop(0)
        if u in seen:
            continue
        seen.add(u)
        try:
            r = S.get(u, timeout=40)
            t = r.content[:int(os.environ.get("PROBE_CAP") or "200000")].decode(r.encoding or "utf-8", "replace") if r.content else ""
            log.append([u, r.status_code, r.url, len(r.content), r.headers.get("Content-Type")])
        except Exception as e:
            log.append([u, str(e)]); continue
        fn = re.sub(r"[^A-Za-z0-9._-]+", "_", u)[-150:]
        open(f"{OUT}/probe/{len(seen):03d}_{fn}.txt", "w").write(u + "\n" + str(r.status_code) + "\n" + t)
        if r.status_code == 200 and depth < 2 and "html" in (r.headers.get("Content-Type") or "html"):
            for h in re.findall(r'(?:src|href)\s*=\s*["\']([^"\'#]+)["\']', t):
                v = urljoin(r.url, h)
                if v.startswith("http") and FOLLOW.search(v) and not re.search(r"\.(pdf|zip|png|jpe?g|gif|css|js|ico|svg)(\?|$)", v, re.I):
                    todo.append((v, depth + 1))
        time.sleep(0.3)
    json.dump(log, open(f"{OUT}/probe.json", "w"), indent=1)
    print("\n".join(str(x) for x in log))


if __name__ == "__main__":
    main()
