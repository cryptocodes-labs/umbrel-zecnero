"""Controles op de Umbrel-bestanden zelf: compose, manifest, Dockerfile, bouwstraat, README.

Zonder YAML-bibliotheek (alleen de standaardbibliotheek): de bestanden zijn
eenvoudig genoeg om per regel te lezen.
"""

import os
import re
import unittest

import control
import helpers
import minerd
import noded
import server
import settings as cfg


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def code_lines(text):
    """Regels zonder commentaar."""
    return [line.split(" #", 1)[0].rstrip() for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def services(compose_text):
    """Knip het compose-bestand in blokken per service."""
    out, name = {}, None
    for line in code_lines(compose_text):
        m = re.match(r"^  ([a-z_]+):$", line)
        if m:
            name = m.group(1)
            out[name] = []
        elif name and line.startswith("    "):
            out[name].append(line.strip())
    return out


COMPOSE = read(helpers.APP_DIR, "docker-compose.yml")
MANIFEST = read(helpers.APP_DIR, "umbrel-app.yml")
DOCKERFILE = read(helpers.ROOT, "Dockerfile")
WORKFLOW = read(helpers.REPO, ".github", "workflows", "zecnero-miner.yml")
MAC_DOCKERFILE = read(helpers.ROOT, "Dockerfile.mac")
NODE_WORKFLOW = read(helpers.REPO, ".github", "workflows", "zecnero-node.yml")
NODE_DOCKERFILE = read(helpers.REPO, "zecnero-node", "Dockerfile")
CONTAINERS = ("web", "miner", "node")
README = read(helpers.APP_DIR, "README.md")
FORBIDDEN_PORTS = {3036, 3333, 3334, 3335, 3336, 3456, 8433, 22557, 22558}


class Compose(unittest.TestCase):
    def setUp(self):
        self.svc = services(COMPOSE)

    def test_vier_services(self):
        self.assertEqual(set(self.svc), {"app_proxy", "web", "miner", "node"})

    def test_afscherming_van_alle_containers(self):
        for name in CONTAINERS:
            lines = self.svc[name]
            with self.subTest(service=name):
                self.assertIn('user: "1000:1000"', lines)
                self.assertIn("read_only: true", lines)
                self.assertIn("- ALL", lines)
                self.assertEqual(lines[lines.index("cap_drop:") + 1], "- ALL")
                self.assertIn("- no-new-privileges:true", lines)
                self.assertIn("core: 0", lines)
                self.assertIn("restart: on-failure", lines)
                self.assertTrue(any(line.startswith("- /tmp:") and "noexec" in line for line in lines))
                self.assertTrue(any(line.startswith("pids_limit:") for line in lines))
                self.assertTrue(any(line.startswith("mem_limit:") for line in lines))

    def test_niets_gevaarlijks(self):
        text = "\n".join(code_lines(COMPOSE))
        for bad in ("privileged", "network_mode", "devices:", "cap_add", "ports:", "docker.sock", "build:",
                    "pid:", "ipc:", "sysctls", "/var/run", "/proc", "/sys", "/dev", "extra_hosts",
                    "volumes_from", "userns_mode", "seccomp", "apparmor", "env_file"):
            self.assertNotIn(bad, text, bad)

    def test_alleen_eigen_volume_onder_app_data(self):
        mounts = [line[2:] for name in CONTAINERS for line in self.svc[name]
                  if line.startswith("- ") and ":/" in line and not line.startswith("- /tmp")]
        self.assertEqual(len(mounts), 8)
        for m in mounts:
            self.assertTrue(m.startswith("${APP_DATA_DIR}/data/"), m)
            self.assertNotIn("..", m)
        self.assertNotIn("volumes:", [line for line in code_lines(COMPOSE) if not line.startswith(" ")])

    def test_miner_kan_opdrachten_alleen_lezen_en_ziet_de_instellingen_niet(self):
        miner, web = self.svc["miner"], self.svc["web"]
        self.assertIn("- ${APP_DATA_DIR}/data/control:/control:ro", miner)
        self.assertIn("- ${APP_DATA_DIR}/data/status:/status", miner)
        self.assertFalse(any("/state" in line or "/node" in line for line in miner))
        self.assertIn("- ${APP_DATA_DIR}/data/state:/state", web)
        self.assertIn("- ${APP_DATA_DIR}/data/control:/control", web)
        self.assertIn("- ${APP_DATA_DIR}/data/status:/status:ro", web)
        self.assertIn("- ${APP_DATA_DIR}/data/node:/node:ro", web)

    def test_node_ziet_alleen_de_opdracht_en_zijn_eigen_map(self):
        node = self.svc["node"]
        mounts = [line for line in node if line.startswith("- ${APP_DATA_DIR}")]
        self.assertEqual(mounts, ["- ${APP_DATA_DIR}/data/control:/control:ro",
                                  "- ${APP_DATA_DIR}/data/node:/node"])
        self.assertIn('command: ["python3", "-I", "-u", "/app/noded.py"]', node)
        self.assertIn("mem_limit: 3g", node)
        self.assertIn("memswap_limit: 3g", node)
        self.assertIn("cpus: 2", node)
        self.assertFalse(any(line.startswith("cpu_shares") for line in node))
        # zecnerod moet tijd hebben om de database netjes te sluiten (bewaker wacht 30 s).
        grace = int(re.search(r"stop_grace_period: (\d+)s", "\n".join(node)).group(1))
        self.assertGreater(grace, noded.STOP_WAIT_S + 10)

    def test_brug_poort_en_naam_kloppen(self):
        self.assertEqual(control.SOLO_BRIDGE_HOST, "cryptocode-zecnero-miner_node_1")
        self.assertNotIn(control.SOLO_BRIDGE_PORT, FORBIDDEN_PORTS)
        self.assertNotEqual(control.SOLO_BRIDGE_PORT, minerd.API_PORT)
        self.assertNotIn(noded.RPC_PORT, FORBIDDEN_PORTS)

    def test_miner_is_ondergeschikt(self):
        miner = self.svc["miner"]
        self.assertIn("cpu_shares: 2", miner)
        self.assertIn(f"cpus: {cfg.THREADS_MAX}", miner)          # plafond = hoogste instelling
        self.assertIn("mem_limit: 6g", miner)
        self.assertIn("memswap_limit: 6g", miner)                # geen swap erbij

    def test_image_van_ghcr_en_voor_alle_gelijk(self):
        images = [line.split(": ", 1)[1] for name in CONTAINERS for line in self.svc[name]
                  if line.startswith("image:")]
        self.assertEqual(len(images), 3)
        self.assertEqual(len(set(images)), 1)
        self.assertRegex(images[0], r"^ghcr\.io/cryptocodes-labs/cryptocode-zecnero-miner:"
                                    r"\d+\.\d+\.\d+(@sha256:[0-9a-f]{64})?$")
        self.assertFalse(any(line.startswith("image:") for line in self.svc["app_proxy"]))

    def test_proxy_wijst_naar_het_dashboard(self):
        proxy = self.svc["app_proxy"]
        self.assertIn("APP_HOST: cryptocode-zecnero-miner_web_1", proxy)
        self.assertIn(f"APP_PORT: {server.PORT}", proxy)

    def test_datamappen_bestaan_in_de_app(self):
        for sub in ("state", "control", "status", "node"):
            self.assertTrue(os.path.isfile(os.path.join(helpers.APP_DIR, "data", sub, ".gitkeep")), sub)

    def test_keten_niet_in_de_backup(self):
        self.assertIn("  - data/node\n", MANIFEST)


class Manifest(unittest.TestCase):
    def field(self, key):
        m = re.search(rf'^{key}:\s*"?([^"\n]*)"?\s*$', MANIFEST, re.M)
        self.assertIsNotNone(m, key)
        return m.group(1)

    def test_naam_en_winkel(self):
        self.assertEqual(self.field("id"), "cryptocode-zecnero-miner")
        self.assertEqual(os.path.basename(helpers.APP_DIR), "cryptocode-zecnero-miner")
        store = read(helpers.REPO, "umbrel-app-store.yml")
        self.assertIn("id: cryptocode", store)                   # app-id moet met de winkel-id beginnen
        self.assertEqual(self.field("manifestVersion"), "1")

    def test_poort_is_vrij(self):
        port = int(self.field("port"))
        self.assertEqual(port, server.PORT)
        self.assertEqual(port, 3838)
        self.assertNotIn(port, FORBIDDEN_PORTS)
        self.assertNotIn(minerd.API_PORT, FORBIDDEN_PORTS)

    def test_versie_overal_gelijk(self):
        version = self.field("version")
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(version, server.APP_VERSION)
        self.assertEqual(COMPOSE.count(f"cryptocode-zecnero-miner:{version}"), 3)

    def test_eerlijke_tekst(self):
        for word in ("GESTOPT", "schatting", "anonieme", "audit", "dunne markt", "seed", "3 minuten"):
            self.assertIn(word, MANIFEST, word)
        self.assertTrue(os.path.isfile(os.path.join(helpers.APP_DIR, "icon.svg")))


class Docker(unittest.TestCase):
    def test_vaste_commit_en_vaste_basis(self):
        self.assertIn("ARG XMRIG_REF=c0c92364c96a261e087752a66787feb4445cf0e1", DOCKERFILE)
        froms = re.findall(r"^FROM (\S+)", DOCKERFILE, re.M)
        self.assertEqual(froms[0], "${NODE_BIN}")
        self.assertEqual(len(froms), 3)
        for f in froms[1:]:
            self.assertRegex(f, r"^debian:trixie@sha256:[0-9a-f]{64}$")
        self.assertIn('test "$(git rev-parse HEAD)" = "$XMRIG_REF"', DOCKERFILE)

    def test_node_programmas_op_vaste_digest(self):
        m = re.search(r"^ARG NODE_BIN=(\S+)$", DOCKERFILE, re.M)
        self.assertRegex(m.group(1), r"^ghcr\.io/cryptocodes-labs/zecnero-node-bin:"
                                     r"\d+\.\d+\.\d+-\d+@sha256:[0-9a-f]{64}$")
        version = read(helpers.REPO, "zecnero-node", "VERSION").strip()
        self.assertIn(f"zecnero-node-bin:{version}@", m.group(1))
        self.assertNotIn("@sha256:" + "0" * 64, m.group(1),
                         "nog geen echte digest: eerst het node-image laten bouwen")
        for check in ("/usr/local/bin/zecnerod --version", "/usr/local/bin/zecnero-bridge --version"):
            self.assertIn(check, DOCKERFILE)

    def test_geen_dev_fee_en_geen_msr(self):
        self.assertIn("kDefaultDonateLevel", DOCKERFILE)
        self.assertIn("kMinimumDonateLevel", DOCKERFILE)
        for flag in ("-DWITH_MSR=OFF", "-DWITH_OPENCL=OFF", "-DWITH_CUDA=OFF"):
            self.assertIn(flag, DOCKERFILE)

    def test_niet_als_root_en_geen_download_van_programmas(self):
        self.assertIn("USER 1000:1000", DOCKERFILE)
        runtime = DOCKERFILE.split("\nFROM ")[-1]
        for bad in ("curl", "wget", "pip", "downloads.zecnero.org", "ADD "):
            self.assertNotIn(bad, runtime, bad)
        self.assertNotIn("downloads.zecnero.org", DOCKERFILE)

    def test_bouw_rekent_niet(self):
        for bad in ("--bench", "--stress", "stratum", "-o ", "--url", "zecnero-test", "build-static-release"):
            self.assertNotIn(bad, "\n".join(code_lines(DOCKERFILE)), bad)

    def test_miner_opdrachtregel_blijft_binnen_de_eisen(self):
        job = {"address": helpers.fake_address(), "pool": "stratum.zecnero.org:3334", "tls": True,
               "fingerprint": "", "threads": 4}
        argv = minerd.build_argv("/usr/local/bin/xmrig-zecnero", job, "tok", minerd.API_PORT, [])
        self.assertIn("--randomx-wrmsr=-1", argv)                # geen MSR-aanpassing
        self.assertIn("--donate-level=0", argv)
        self.assertIn("--http-host=127.0.0.1", argv)             # API alleen intern
        self.assertIn("--cpu-priority=0", argv)
        self.assertEqual(minerd.BOOT_GRACE_S, 3 * 60)
        self.assertEqual(minerd.ALGO, "rx/zecnero2")


class Bouwstraat(unittest.TestCase):
    def test_acties_op_vaste_commit(self):
        uses = re.findall(r"uses:\s*(\S+)", WORKFLOW)
        self.assertGreaterEqual(len(uses), 5)
        for u in uses:
            self.assertRegex(u, r"^[\w./-]+@[0-9a-f]{40}$", u)

    def test_rechten_zo_klein_mogelijk(self):
        self.assertIn("permissions:\n  contents: read\n", WORKFLOW)
        # Alleen de twee jobs die een image uitbrengen mogen schrijven.
        self.assertEqual(WORKFLOW.count("packages: write"), 2)
        self.assertEqual(WORKFLOW.count("persist-credentials: false"), WORKFLOW.count("actions/checkout@"))
        image_job = WORKFLOW.split("\n  image:\n")[1].split("\n  mac-image:\n")[0]
        self.assertIn("packages: write", image_job)
        self.assertIn("needs: [container]", image_job)
        self.assertIn("refs/heads/master", image_job)
        self.assertIn("needs: [test, herkomst]", WORKFLOW)

    def test_nooit_minen_in_de_bouwstraat(self):
        scripts = "\n".join(code_lines(WORKFLOW) + code_lines(read(helpers.ROOT, "ci", "containertest.py"))
                            + code_lines(read(helpers.ROOT, "ci", "herkomst.sh")))
        for bad in ("stratum", "--bench", "--stress", "meet.py", "pool.zecnero.org", "--url", "--privileged"):
            self.assertNotIn(bad, scripts, bad[:40])
        # De echte miner wordt alleen aangeroepen voor het versienummer.
        self.assertEqual(re.findall(r'"/usr/local/bin/xmrig-zecnero", "([^"]+)"', scripts), ["--version"])
        test = read(helpers.ROOT, "ci", "containertest.py")
        self.assertNotIn('"/api/start", {"', test)
        self.assertEqual(test.count("/api/start"), 2)            # beide keren moet het geweigerd worden
        self.assertIn("--proefstart", test)

    def test_alleen_amd64_en_geen_overschrijven(self):
        before_mac, mac_job = WORKFLOW.split("\n  # Voor de Mac (Apple-chip)")
        # Het image voor de Umbrel: alleen amd64.
        self.assertIn("platforms: linux/amd64", before_mac)
        self.assertNotIn("arm64", before_mac.split("\njobs:\n")[1])
        self.assertIn("Bestaat deze versie al?", before_mac)
        # De Mac-versie: alleen arm64, alleen Dockerfile.mac, eigen tag, nooit overschrijven.
        self.assertIn("runs-on: ubuntu-24.04-arm", mac_job)
        self.assertIn("--platform linux/arm64 -f zecnero-miner/Dockerfile.mac", mac_job)
        self.assertNotIn("amd64", mac_job)
        self.assertIn("Bestaat deze versie al?", mac_job)
        self.assertIn(":${{ steps.v.outputs.version }}-mac", mac_job)
        self.assertEqual(mac_job.count("refs/heads/master"), 3)   # inloggen, controleren, uitbrengen
        self.assertIn("needs: [test, herkomst]", mac_job)
        self.assertIn("herkomst.sh zecnero-miner/Dockerfile.mac", WORKFLOW)

    def test_mac_versie_zelfde_bron_en_afscherming(self):
        ref = re.search(r"^ARG XMRIG_REF=([0-9a-f]{40})$", DOCKERFILE, re.M).group(1)
        self.assertIn(f"ARG XMRIG_REF={ref}\n", MAC_DOCKERFILE)
        self.assertEqual(re.findall(r"^FROM (\S+)", MAC_DOCKERFILE, re.M)[1],
                         re.findall(r"^FROM (\S+)", DOCKERFILE, re.M)[-1])
        for must in ("kDefaultDonateLevel", "kMinimumDonateLevel", '"rx/zecnero2"', "-DWITH_MSR=OFF",
                     "USER 1000:1000", 'test "$(git rev-parse HEAD)" = "$XMRIG_REF"'):
            self.assertIn(must, MAC_DOCKERFILE)
        for bad in ("nodebin", "zecnerod", "zecnero-bridge", "--bench", "march=native"):
            self.assertNotIn(bad, MAC_DOCKERFILE)

    def test_herkomst_gebruikt_de_release_sleutel(self):
        sh = read(helpers.ROOT, "ci", "herkomst.sh")
        self.assertIn('FINGERPRINT="FFFC8AC02BF7B4B450B43B1F653209A344E75767"', sh)
        self.assertIn("VALIDSIG", sh)
        self.assertIn("set -euo pipefail", sh)


class NodeBouw(unittest.TestCase):
    def test_vaste_commits_uit_de_ondertekende_release(self):
        self.assertIn("ARG ZECNEROD_REF=e5301a84218ff293fc4a1b89056e58bb61963d7c", NODE_DOCKERFILE)
        self.assertIn("ARG BRIDGE_REF=5d6a69a121c1e87a803c74cf307b69395f9a666a", NODE_DOCKERFILE)
        self.assertIn('test "$(git rev-parse HEAD)" = "$ZECNEROD_REF"', NODE_DOCKERFILE)
        self.assertIn('test "$(git rev-parse HEAD)" = "$BRIDGE_REF"', NODE_DOCKERFILE)
        froms = re.findall(r"^FROM (\S+)", NODE_DOCKERFILE, re.M)
        self.assertRegex(froms[0], r"^rust:[\w.-]+@sha256:[0-9a-f]{64}$")
        self.assertEqual(froms[1], "scratch")

    def test_geen_ingebouwde_miner_en_vaste_afhankelijkheden(self):
        code = "\n".join(code_lines(NODE_DOCKERFILE))
        self.assertIn('--features "default-release-binaries mainnet-release"', code)
        self.assertNotIn("--features internal-miner", code)
        self.assertNotIn('"internal-miner', code)
        self.assertGreaterEqual(code.count("--locked"), 2)
        for bad in ("curl", "wget", "ADD ", "--bench", "stratum", "check-template", "start"):
            self.assertNotIn(bad, code, bad)

    def test_bouwstraat_van_de_node(self):
        uses = re.findall(r"uses:\s*(\S+)", NODE_WORKFLOW)
        self.assertGreaterEqual(len(uses), 2)
        for u in uses:
            self.assertRegex(u, r"^[\w./-]+@[0-9a-f]{40}$", u)
        self.assertIn("permissions:\n  contents: read\n", NODE_WORKFLOW)
        self.assertEqual(NODE_WORKFLOW.count("packages: write"), 1)
        self.assertEqual(NODE_WORKFLOW.count("persist-credentials: false"), NODE_WORKFLOW.count("actions/checkout@"))
        self.assertIn("refs/heads/master", NODE_WORKFLOW)
        self.assertIn("herkomst.sh zecnero-node/Dockerfile", NODE_WORKFLOW)
        scripts = "\n".join(code_lines(NODE_WORKFLOW))
        for bad in ("stratum", "--bench", "pool.zecnero.org", "--privileged", "zecnerod start",
                    "check-template", "docker run"):
            self.assertNotIn(bad, scripts, bad)


class Leesmij(unittest.TestCase):
    def test_wat_erin_moet_staan(self):
        for text in ("schatting", "Krakpot", "15 tot 25 watt", "vm.nr_hugepages=1280", "2,5 GB",
                     "vm.nr_hugepages=0", "Public", "versienummer", "stoppen en daarna starten",
                     "app-data/cryptocode-zecnero-miner", "meet.py", "cryptocode-zecnero-miner_miner_1",
                     "seed", "audit", "Dunne markt", "cpus: 12", "ghcr.io/cryptocodes-labs"):
            self.assertIn(text, README, text)

    def test_app_zet_huge_pages_niet_zelf_aan(self):
        app_code = "".join(read(helpers.APP, f) for f in os.listdir(helpers.APP) if f.endswith(".py"))
        for bad in ("nr_hugepages", "sysctl", "--randomx-1gb-pages", "/dev/cpu", "wrmsr=true", "modprobe"):
            self.assertNotIn(bad, app_code, bad)
        self.assertNotIn("sysctl", "\n".join(code_lines(COMPOSE)))

    def test_geen_sleutels_of_handel_in_de_code(self):
        app_code = "".join(read(helpers.APP, f) for f in os.listdir(helpers.APP) if f.endswith(".py"))
        for bad in ("api_key", "apikey", "api_secret", "private_key", "mnemonic", "/order", "withdraw", "place_order"):
            self.assertNotIn(bad, app_code.lower(), bad)


if __name__ == "__main__":
    unittest.main()
