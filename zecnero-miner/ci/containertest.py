#!/usr/bin/env python3
"""Containertest voor de bouwstraat. Start de app zoals Umbrel dat doet en
controleert de afscherming. De miner wordt hier NOOIT gestart: er wordt nergens
op Start gedrukt, en de test faalt als er toch een miner-proces draait.

De eigen node (solo-stand) wordt hier niet op het hoofdnet gestart. Alleen:
versie, een controle van de instellingen, en een proef op regtest (een eigen
proefketen zonder verbinding met wie dan ook) waarbij de brug één blok
samenstelt en de node dat goedkeurt. Dat blok wordt niet doorgerekend.

Gebruik: containertest.py <map van de repo>   (het image zecnero-miner-ci:test moet bestaan)
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

REPO = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.join(REPO, "zecnero-miner", "app"))
import address  # noqa: E402

PROJECT = "cryptocode-zecnero-miner"
APP = os.path.join(REPO, "cryptocode-zecnero-miner")
CI = os.path.join(REPO, "zecnero-miner", "ci")
URL = "http://127.0.0.1:3838"
failed = []


def sh(*cmd, check=True, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} -> {r.returncode}\n{r.stdout}\n{r.stderr}")
    return r


def check(name, ok, detail=""):
    print(("ok   " if ok else "FOUT ") + name + (f"  [{detail}]" if detail and not ok else ""), flush=True)
    if not ok:
        failed.append(name)


def get(path):
    with urllib.request.urlopen(URL + path, timeout=10) as r:
        return r.status, r.read().decode()


POST = r'''
import json, sys, urllib.request, urllib.error
req = urllib.request.Request(sys.argv[1], data=sys.argv[2].encode(), method="POST",
      headers={"Content-Type": "application/json", "X-ZMR-Dashboard": "1"})
try:
    with urllib.request.urlopen(req, timeout=10) as r:
        print(r.status, r.read().decode())
except urllib.error.HTTPError as e:
    print(e.code, e.read().decode())
'''


def post_inside(container, url, body):
    """POST vanuit een container zelf (python zit in het image)."""
    out = sh("docker", "exec", container, "python3", "-I", "-c", POST, url, json.dumps(body)).stdout
    code, _, text = out.strip().partition(" ")
    return int(code), text


def main():
    data = tempfile.mkdtemp(prefix="zmr-appdata-")
    # Zoals umbreld: de app-map kopiëren zonder .gitkeep, eigenaar 1000:1000.
    sh("rsync", "--archive", "--exclude", ".gitkeep", APP + "/", data + "/")
    sh("sudo", "chown", "-R", "1000:1000", data)
    sh("sudo", "chmod", "755", data)             # de runner moet het compose-bestand nog kunnen lezen
    cpus = min(12, os.cpu_count() or 1)
    env = dict(os.environ, APP_DATA_DIR=data, CI_CPUS=str(cpus))
    compose = ["docker", "compose", "-p", PROJECT, "-f", os.path.join(data, "docker-compose.yml"),
               "-f", os.path.join(CI, "compose.ci.yml")]
    sh(*compose, "up", "-d", "web", "miner", "node", env=env)
    try:
        web = sh(*compose, "ps", "-q", "web", env=env).stdout.strip()
        miner = sh(*compose, "ps", "-q", "miner", env=env).stdout.strip()
        node = sh(*compose, "ps", "-q", "node", env=env).stdout.strip()
        check("alle drie de containers bestaan", bool(web and miner and node))

        # --- dashboard antwoordt
        html = ""
        for _ in range(40):
            try:
                code, html = get("/")
                if code == 200:
                    break
            except (OSError, urllib.error.URLError):
                time.sleep(0.5)
        check("dashboard antwoordt", "Zecnero Miner" in html and 'lang="nl"' in html)

        st = {}
        for _ in range(40):
            st = json.loads(get("/api/status")[1])
            if st.get("miner") and st["miner"].get("miner_version"):
                break
            time.sleep(0.5)
        check("na installatie GESTOPT", st.get("state") == "GESTOPT" and st.get("armed") is False
              and st.get("effective_run") is False, json.dumps(st)[:300])
        m = st.get("miner") or {}
        check("miner-container meldt zich, gestopt", m.get("state") == "GESTOPT" and m.get("running") is False, str(m)[:300])
        check("miner is de zelfgebouwde 6.26.0-zmr", "6.26.0-zmr" in (m.get("miner_version") or ""), str(m.get("miner_version")))
        cpus, cores = st.get("cpus"), st.get("cores")
        check("kernen gelezen in de container", isinstance(cores, int) and cores >= 1
              and isinstance(cpus, int) and cpus >= cores, f"cpus={cpus} cores={cores}")
        code, text = get("/api/history")
        hist = json.loads(text)
        check("grafiekgegevens bereikbaar", code == 200 and isinstance(hist.get("hs"), list)
              and isinstance(hist.get("net"), list), text[:200])

        # --- start zonder adres wordt geweigerd
        code, text = post_inside(web, "http://127.0.0.1:3838/api/start", {})
        check("start zonder adres geweigerd (400)", code == 400, f"{code} {text}")

        # --- de weg die jij zelf neemt: van de host via de gepubliceerde poort. Dat
        # komt bij de container binnen vanaf de gateway, net als de Umbrel-proxy.
        req = urllib.request.Request(URL + "/api/stop", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-ZMR-Dashboard": "1"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                host_code = r.status
        except urllib.error.HTTPError as e:
            host_code = e.code
        check("knoppen werken vanaf de host (via de gateway)", host_code == 200, str(host_code))

        # --- een andere container op hetzelfde netwerk mag niet op de knoppen drukken
        info = json.loads(sh("docker", "inspect", web).stdout)[0]
        net = next(iter(info["NetworkSettings"]["Networks"]))
        web_ip = info["NetworkSettings"]["Networks"][net]["IPAddress"]
        out = sh("docker", "run", "--rm", "--network", net, "zecnero-miner-ci:test", "python3", "-I", "-c", POST,
                 f"http://{web_ip}:3838/api/stop", "{}").stdout
        check("andere container krijgt 403 op de knoppen", out.startswith("403"), out[:200])
        code, text = post_inside(miner, f"http://{web_ip}:3838/api/start", {})
        check("ook de miner-container zelf krijgt 403", code == 403, f"{code} {text}")

        # --- adres invullen start niets
        fake = address.bech32m_encode("nu", [(i * 7 + 3) % 32 for i in range(98)])
        code, text = post_inside(web, "http://127.0.0.1:3838/api/settings", {"address": fake})
        check("geldig adres wordt bewaard", code == 200, f"{code} {text}")
        time.sleep(8)
        st = json.loads(get("/api/status")[1])
        check("adres ingevuld maar niet gestart: blijft GESTOPT", st["state"] == "GESTOPT" and not st["effective_run"])

        # --- afscherming, voor alle containers
        for name, cid in (("web", web), ("miner", miner), ("node", node)):
            i = json.loads(sh("docker", "inspect", cid).stdout)[0]
            hc = i["HostConfig"]
            check(f"{name}: draait als gebruiker 1000", sh("docker", "exec", cid, "id", "-u").stdout.strip() == "1000")
            check(f"{name}: groep 1000", sh("docker", "exec", cid, "id", "-g").stdout.strip() == "1000")
            check(f"{name}: bestandssysteem alleen-lezen", hc["ReadonlyRootfs"] is True)
            check(f"{name}: schrijven naar / mislukt", sh("docker", "exec", cid, "touch", "/x", check=False).returncode != 0)
            check(f"{name}: schrijven naar /app mislukt", sh("docker", "exec", cid, "touch", "/app/x", check=False).returncode != 0)
            check(f"{name}: niet privileged", hc["Privileged"] is False)
            check(f"{name}: alle capabilities weg", [c.upper() for c in (hc.get("CapDrop") or [])] == ["ALL"] and not hc.get("CapAdd"))
            check(f"{name}: no-new-privileges", any("no-new-privileges" in s for s in (hc.get("SecurityOpt") or [])))
            check(f"{name}: geen host-netwerk", hc["NetworkMode"] != "host")
            check(f"{name}: geen devices", not hc.get("Devices"))
            check(f"{name}: geen host-pid of host-ipc", hc.get("PidMode") in ("", None) and hc.get("IpcMode") in ("private", "shareable", "", None))
            mounts = [(x["Type"], x.get("Source", ""), x["Destination"], x["RW"]) for x in i["Mounts"]]
            check(f"{name}: alleen eigen app-data gekoppeld",
                  all(t == "bind" and src.startswith(data + "/data/") for t, src, _, _ in mounts), str(mounts))
            check(f"{name}: geen docker-socket", not any("docker.sock" in src for _, src, _, _ in mounts))
            status = sh("docker", "exec", cid, "cat", "/proc/1/status").stdout
            fields = dict(line.split(":\t", 1) for line in status.splitlines() if ":\t" in line)
            check(f"{name}: geen beheerrechten in het proces (CapEff 0)", int(fields.get("CapEff", "1"), 16) == 0, fields.get("CapEff"))
            check(f"{name}: geen beheerrechten te erven (CapBnd 0)", int(fields.get("CapBnd", "1"), 16) == 0, fields.get("CapBnd"))
            check(f"{name}: NoNewPrivs staat aan", fields.get("NoNewPrivs", "").strip() == "1")
            ps = sh("docker", "top", cid, "-eo", "pid,comm,args").stdout
            check(f"{name}: er draait geen miner", "xmrig" not in ps.lower(), ps)
            check(f"{name}: er draait geen node of brug", "zecnerod" not in ps and "zecnero-bridge" not in ps, ps)

        mi = json.loads(sh("docker", "inspect", miner).stdout)[0]
        check("miner: geen poorten gepubliceerd", not (mi["HostConfig"].get("PortBindings") or {}))
        check("miner: /control alleen-lezen", sh("docker", "exec", miner, "touch", "/control/x", check=False).returncode != 0)
        check("miner: /state bestaat daar niet", sh("docker", "exec", miner, "ls", "/state", check=False).returncode != 0)
        check("web: /status alleen-lezen", sh("docker", "exec", web, "touch", "/status/x", check=False).returncode != 0)
        check("miner: laagste gewicht en grenzen", mi["HostConfig"]["CpuShares"] == 2 and mi["HostConfig"]["Memory"] == 6 * 1024 ** 3
              and mi["HostConfig"]["NanoCpus"] == cpus * 10 ** 9, str({k: mi["HostConfig"][k] for k in ("CpuShares", "Memory", "NanoCpus")}))

        no = json.loads(sh("docker", "inspect", node).stdout)[0]
        check("node: geen poorten gepubliceerd", not (no["HostConfig"].get("PortBindings") or {}))
        check("node: /control alleen-lezen", sh("docker", "exec", node, "touch", "/control/x", check=False).returncode != 0)
        check("node: /state en /status bestaan daar niet",
              sh("docker", "exec", node, "ls", "/state", check=False).returncode != 0
              and sh("docker", "exec", node, "ls", "/status", check=False).returncode != 0)
        check("node: eigen map schrijfbaar (data/node, eigenaar 1000)",
              sh("docker", "exec", node, "touch", "/node/.schrijftest", check=False).returncode == 0)
        check("web: /node alleen-lezen", sh("docker", "exec", web, "touch", "/node/x", check=False).returncode != 0)
        check("node: grenzen 2 kernen en 3 GB", no["HostConfig"]["Memory"] == 3 * 1024 ** 3
              and no["HostConfig"]["NanoCpus"] == 2 * 10 ** 9 and no["HostConfig"]["CpuShares"] in (0, 1024),
              str({k: no["HostConfig"][k] for k in ("CpuShares", "Memory", "NanoCpus")}))
        node_st = {}
        for _ in range(20):
            node_st = (json.loads(get("/api/status")[1]).get("node") or {})
            if node_st.get("state"):
                break
            time.sleep(0.5)
        check("node staat UIT in de pool-stand", node_st.get("state") == "UIT" and node_st.get("node_running") is False,
              str(node_st)[:300])

        # --- de eigen node: versie, instellingen en een proef op regtest. Nooit het hoofdnet.
        v = sh("docker", "exec", node, "/usr/local/bin/zecnerod", "--version").stdout
        check("zecnerod --version is 1.0.0", "1.0.0" in v, v[:200])
        v = sh("docker", "exec", node, "/usr/local/bin/zecnero-bridge", "--version").stdout
        check("zecnero-bridge --version is 0.2.0", v.startswith("zecnero-bridge 0.2.0"), v[:200])
        with open(os.path.join(REPO, "zecnero-miner", "tests", "fixtures", "regtest_orchard.json")) as f:
            orchard = bytes.fromhex(json.load(f)["orchard_raw_addr"])
        main_addr = address.ua_encode({address.TYPECODE_ORCHARD: orchard}, "nu")
        r = sh("docker", "exec", node, "python3", "-I", "/app/noded.py", "--config-proef", main_addr, check=False)
        check("node keurt de hoofdnet-instellingen met een Orchard-adres goed", r.returncode == 0,
              (r.stdout + r.stderr)[-600:])
        reg_addr = address.ua_encode({address.TYPECODE_ORCHARD: orchard}, "nuregtest")
        t0 = time.monotonic()
        r = sh("docker", "exec", node, "python3", "-I", "/app/noded.py", "--regtest-proef", reg_addr, check=False)
        print(r.stdout[-1500:])
        check("regtest: brug stelt een blok samen dat naar een Orchard-adres uitbetaalt en de node keurt het goed",
              r.returncode == 0, (r.stdout + r.stderr)[-800:])
        print(f"    (proef duurde {time.monotonic() - t0:.0f} s)")
        ps = sh("docker", "top", node, "-eo", "pid,comm,args").stdout
        check("na de proef draait er geen node of brug meer", "zecnerod" not in ps and "zecnero-bridge" not in ps, ps)

        # --- het programma zelf: alleen versie en proefstart, nooit minen
        v = sh("docker", "exec", miner, "/usr/local/bin/xmrig-zecnero", "--version").stdout
        check("xmrig-zecnero --version", "6.26.0-zmr" in v, v[:200])
        r = sh("docker", "exec", miner, "python3", "-I", "/app/minerd.py", "--proefstart", check=False)
        check("proefstart met de echte opdrachtregel (--dry-run)", r.returncode == 0, (r.stdout + r.stderr)[-600:])

        # --- bewaren: herstart van de container
        sh(*compose, "restart", "web", env=env)
        st = {}
        for _ in range(40):
            try:
                st = json.loads(get("/api/status")[1])
                break
            except (OSError, urllib.error.URLError):
                time.sleep(0.5)
        check("na herstart: adres bewaard en nog steeds GESTOPT",
              st.get("settings", {}).get("address") == fake and st.get("state") == "GESTOPT" and st.get("armed") is False)
        ps = sh("docker", "top", miner, "-eo", "pid,comm,args").stdout
        check("aan het eind draait er nog steeds geen miner", "xmrig" not in ps.lower(), ps)
        ps = sh("docker", "top", node, "-eo", "pid,comm,args").stdout
        check("aan het eind draait er nog steeds geen node", "zecnerod" not in ps, ps)
    finally:
        print(sh(*compose, "logs", "--no-color", "--tail", "40", env=env, check=False).stdout)
        sh(*compose, "down", "--timeout", "5", env=env, check=False)
        sh("sudo", "rm", "-rf", data, check=False)

    if failed:
        print(f"\n{len(failed)} controle(s) mislukt: " + "; ".join(failed))
        return 1
    print("\nAlle containercontroles geslaagd.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
