# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Graphics cards: what the host says about them, and the plugin that reads them from inside a VM."""
import time
import urllib.error
from types import SimpleNamespace

from fastapi.testclient import TestClient

GB = 2**30
MIB = 2**20

# What nvidia_gpu_exporter serves, cut down to the lines that matter (the uuid ties them together).
NVIDIA_SMI = """\
# HELP nvidia_smi_utilization_gpu_ratio utilization.gpu [%]
# TYPE nvidia_smi_utilization_gpu_ratio gauge
nvidia_smi_gpu_info{uuid="df6e7a7c-7314-46f8-abc4-b88b36dcf3aa",name="NVIDIA GeForce RTX 3060",driver_version="550.120",index="0"} 1
nvidia_smi_utilization_gpu_ratio{uuid="df6e7a7c-7314-46f8-abc4-b88b36dcf3aa"} 0.42
nvidia_smi_memory_used_bytes{uuid="df6e7a7c-7314-46f8-abc4-b88b36dcf3aa"} 7.06740224e+08
nvidia_smi_memory_total_bytes{uuid="df6e7a7c-7314-46f8-abc4-b88b36dcf3aa"} 1.2884901888e+10
nvidia_smi_power_draw_watts{uuid="df6e7a7c-7314-46f8-abc4-b88b36dcf3aa"} 28.07
nvidia_smi_temperature_gpu{uuid="df6e7a7c-7314-46f8-abc4-b88b36dcf3aa"} 34
nvidia_smi_fan_speed_ratio{uuid="df6e7a7c-7314-46f8-abc4-b88b36dcf3aa"} 0.3
nvidia_smi_last_collect_success 1
go_goroutines 9
"""
# NVIDIA's DCGM exporter: percentages and mebibytes, the model as a label, two cards.
DCGM = """\
DCGM_FI_DEV_GPU_UTIL{gpu="1",UUID="GPU-bbbb",modelName="Tesla T4",Hostname="llm"} 5
DCGM_FI_DEV_GPU_UTIL{gpu="0",UUID="GPU-aaaa",modelName="Tesla T4",Hostname="llm"} 87
DCGM_FI_DEV_FB_USED{gpu="0",UUID="GPU-aaaa",modelName="Tesla T4"} 14000
DCGM_FI_DEV_FB_FREE{gpu="0",UUID="GPU-aaaa",modelName="Tesla T4"} 1109
DCGM_FI_DEV_GPU_TEMP{gpu="0",UUID="GPU-aaaa",modelName="Tesla T4"} 71
DCGM_FI_DEV_POWER_USAGE{gpu="0",UUID="GPU-aaaa",modelName="Tesla T4"} 66.5
"""
OLLAMA_PS = """{"models":[
 {"name":"small:4b","model":"small:4b","size":3000000000,"size_vram":3000000000,"expires_at":"2318-01-01T00:00:00.123456789Z",
  "details":{"parameter_size":"4.3B","quantization_level":"Q4_0"},"context_length":16384},
 {"name":"big:30b","size":20000000000,"size_vram":8000000000,"expires_at":"%s","details":{"parameter_size":"30B","quantization_level":"Q4_K_M"}}]}"""


def node(graph, name):
    return next(n for n in graph["nodes"] if n["name"] == name)


def titles(graph):
    return [f["title"] for f in graph["findings"]]


def build(**values):
    from esxigalaxy.config import load_plugins, load_settings
    from esxigalaxy.state import EsxiState
    s = load_settings({"mode": "sample", **values})
    st = EsxiState(s, load_plugins(s))
    return st, st.refresh_once()


def plugin(fetch, **own):
    from esxigalaxy.plugins.gpu import GpuReadings
    settings = SimpleNamespace(**{"metrics_port": 9835, "ollama_port": 11434, "addresses": "", "poll_seconds": 10, "vram_warn_pct": 90,
                                  "temp_warn": 85, **own})
    return GpuReadings(settings, SimpleNamespace(mode="live"), fetch=fetch)


# ---------------------------------------------------------------------------------------------- what the host says
def test_a_card_a_vm_holds_is_drawn_with_a_line_to_that_vm(settings):
    _st, g = build()
    card = node(g, "GeForce RTX 3060")
    assert card["kind"] == "external" and card["scope"] == "gpu" and card["subkind"] == "Graphics card"
    assert card["gpu"]["mode"] == "passthrough" and card["gpu"]["model"] == "GA106 [GeForce RTX 3060]"
    assert card["gpu"]["vms"] == [{"id": "wl:linux/VM/llm-01", "name": "llm-01", "on": True}]
    assert card["gpu"]["live"] is None and card["risk"]["level"] == "ok"            # the plugin is off: the card is known, its load is not
    vm = node(g, "llm-01")
    assert [p["part"] for p in vm["pods"]] == ["compute", "disk", "gpu"] and vm["pods"][2]["hostId"] == card["id"]
    assert vm["vm"]["gpu"] == {"cards": [card["id"]], "address": "", "models": [], "ollama": None}
    e = next(e for e in g["edges"] if e["type"] == "gpu")
    assert (e["source"], e["target"]) == (vm["id"], card["id"]) and e["evidence"] == ["observed"]
    assert e["traffic"]["idle"] is True and e["net"]["rateText"] == "" and e["details"] == ["passed through · 2 PCI functions"]
    assert node(g, "web-01")["vm"]["gpu"] is None
    assert g["estate"]["gpus"][0]["vm"] == "llm-01" and g["estate"]["gpus"][0]["read"] is False
    assert not any("3060" in t for t in titles(g))


def test_the_hosts_own_console_card_is_listed_but_not_drawn(settings):
    _st, g = build()
    host = next(n for n in g["nodes"] if n["kind"] == "host")
    assert [(c["name"], c["mode"], c["vms"], bool(c["id"])) for c in host["esx"]["gpus"]] == [
        ("GeForce RTX 3060", "passthrough", ["llm-01"], True), ("ASPEED Graphics Family", "host", [], False)]
    assert [n["name"] for n in g["nodes"] if n.get("gpu")] == ["GeForce RTX 3060"]


def test_cards_nobody_can_use_are_pointed_out():
    from esxigalaxy.graph import gpu_cards
    from esxigalaxy.sample import SampleHost
    from esxigalaxy.config import load_settings
    from esxigalaxy.graph import Builder
    snap = SampleHost().snapshot(1_800_000_000.0)
    llm = next(v for v in snap["vms"] if v["name"] == "llm-01")

    def findings(s):
        g = Builder(load_settings({"mode": "sample"}), s, history=None, sources={}, now=s["at"]).build()
        return node(g, "GeForce RTX 3060"), [f for f in g["findings"] if f["id"].startswith("vm:gpu-")]

    llm["powerState"] = "poweredOff"
    snap["hosts"][0]["gpus"][0]["vms"] = []                                          # the host only lists running VMs
    card, fs = findings(snap)
    assert card["gpu"]["vms"][0]["on"] is False and [f["title"] for f in fs] == ["GeForce RTX 3060 is held by llm-01, which is powered off"]
    assert fs[0]["severity"] == "info" and card["risk"]["level"] == "ok"
    assert next(e for e in Builder(load_settings({"mode": "sample"}), snap, history=None, sources={}, now=snap["at"]).build()["edges"]
                if e["type"] == "gpu")["evidence"] == []                             # drawn dashed
    llm["passthrough"] = []
    card, fs = findings(snap)
    assert card["gpu"]["vms"] == [] and [f["title"] for f in fs] == ["GeForce RTX 3060 is set aside for a VM, and no VM has it"]
    # a card shared between VMs (vGPU) has no PCI address in the VM: the host's own list ties them together
    snap["hosts"][0]["gpus"][0].update(type="shared", passthruEnabled=False, vms=[snap["vms"][0]["id"], snap["vms"][1]["id"]])
    shared = gpu_cards(snap)[0]
    assert shared["mode"] == "shared" and [h["vm"]["name"] for h in shared["holders"]] == ["web-01", "web-02"]
    assert findings(snap)[1] == []


# ---------------------------------------------------------------------------------------------- reading the exporters
def test_both_exporters_are_understood():
    from esxigalaxy.plugins.gpu import parse_metrics
    cards, exporter = parse_metrics(NVIDIA_SMI)
    assert exporter == "nvidia_gpu_exporter" and len(cards) == 1
    c = cards[0]
    assert (c["name"], c["driver"], c["util"], c["tempC"], c["powerW"], c["fan"]) == ("NVIDIA GeForce RTX 3060", "550.120", 0.42, 34, 28.07, 0.3)
    assert c["memUsed"] == 706740224 and c["memTotal"] == 12 * GB
    cards, exporter = parse_metrics(DCGM)
    assert exporter == "DCGM exporter" and [c["key"] for c in cards] == ["GPU-aaaa", "GPU-bbbb"]     # in the cards' own order
    a, b = cards
    assert (a["name"], a["util"], a["tempC"], a["powerW"]) == ("Tesla T4", 0.87, 71, 66.5)
    assert a["memUsed"] == 14000 * MIB and a["memTotal"] == 15109 * MIB                              # total = used + free
    assert b["util"] == 0.05 and b["memUsed"] is None and b["memTotal"] is None
    assert parse_metrics("go_goroutines 9\nnode_load1 0.4\nnot a metric line\n") == ([], "")
    assert parse_metrics('nvidia_smi_utilization_gpu_ratio{uuid="x"} NaN\nnvidia_smi_temperature_gpu{uuid="x"} hot\n') == ([], "")


def test_ollama_models_say_how_much_of_each_is_on_the_card():
    from esxigalaxy.plugins.gpu import parse_ollama
    now = 1_800_000_000.0
    soon = time.strftime("%Y-%m-%dT%H:%M:%S.5-00:00", time.gmtime(now + 120))
    big, small = parse_ollama(OLLAMA_PS % soon, now)
    assert (big["name"], big["vramShare"], big["params"], big["quant"]) == ("big:30b", 0.4, "30B", "Q4_K_M") and 119 <= big["expiresS"] <= 121
    assert small["vramShare"] == 1.0 and small["context"] == 16384 and small["expiresS"] is None       # "never unload" is a far-off year
    assert parse_ollama('{"models": null}', now) == [] and parse_ollama("[]", now) == []


def test_addresses_typed_in_settings_win_over_what_the_vm_reports():
    from esxigalaxy.plugins.gpu import parse_addresses
    assert parse_addresses("LLM box = 192.0.2.50\n# note\nbad = http://x/y\nother=llm.example.net\n=1.2.3.4") == {
        "llm box": "192.0.2.50", "other": "llm.example.net"}
    p = plugin(lambda url: "", addresses="llm box = 192.0.2.50")
    assert p.address_of("LLM box", ["192.0.2.31"]) == "192.0.2.50"
    assert p.address_of("other", ["169.254.3.3", "192.0.2.31"]) == "192.0.2.31" and p.address_of("other", []) == ""


def test_the_plugin_reads_each_watched_vm_and_remembers_how_busy_it_was():
    asked, answers = [], {"util": 0.2}

    def fetch(url):
        asked.append(url)
        if url.endswith("/metrics"):
            return NVIDIA_SMI.replace("} 0.42", "} %s" % answers["util"])
        if url.endswith("/api/ps"):
            return OLLAMA_PS % ""
        return '{"version":"0.9.1"}'

    p = plugin(fetch)
    assert p.reading("vm-1") is None                                                  # not watched yet
    p.watch([{"id": "vm-1", "name": "llm", "ips": ["192.0.2.31"]}])
    r = p.reading("vm-1", 1000.0)
    assert r["waiting"] is True and r["cards"] == [] and r["address"] == "192.0.2.31"
    for i, util in enumerate((0.2, 0.9, 0.4)):
        answers["util"] = util
        p.poll(1000.0 + 10 * i)
    assert asked[:3] == ["http://192.0.2.31:9835/metrics", "http://192.0.2.31:11434/api/ps", "http://192.0.2.31:11434/api/version"]
    assert asked.count("http://192.0.2.31:11434/api/version") == 1                    # the version is asked once
    r = p.reading("vm-1", 1021.0)
    c = r["cards"][0]
    assert (c["util"], c["utilPeak"], c["utilAvg"], c["spark"]) == (0.4, 0.9, 0.5, [0.2, 0.9, 0.4])
    assert r["metrics"] == {"enabled": True, "port": 9835, "ok": True, "exporter": "nvidia_gpu_exporter", "error": "", "ageS": 1.0}
    assert r["ollama"]["ok"] and r["ollama"]["version"] == "0.9.1" and [m["name"] for m in r["models"]] == ["big:30b", "small:4b"]
    assert p.source() == {"vms": 1, "answering": 1, "models": 2, "pollSeconds": 10}
    p.watch([])                                                                       # the VM was switched off
    assert p.reading("vm-1") is None and p.source()["vms"] == 0


def test_a_missed_answer_keeps_the_last_reading_briefly_then_says_why():
    state = {"up": True}

    def fetch(url):
        if not state["up"]:
            raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        return NVIDIA_SMI if url.endswith("/metrics") else '{"models":[]}' if url.endswith("/api/ps") else "{}"

    p = plugin(fetch)
    p.watch([{"id": "vm-1", "name": "llm", "ips": ["192.0.2.31"]}])
    p.poll(1000.0)
    state["up"] = False
    p.poll(1010.0)
    r = p.reading("vm-1", 1011.0)
    assert r["cards"][0]["util"] == 0.42 and r["metrics"]["ok"] and r["metrics"]["ageS"] == 11.0     # one miss does not blank the card
    for t in (1020.0, 1030.0, 1040.0):
        p.poll(t)
    r = p.reading("vm-1", 1041.0)
    assert r["cards"] == [] and r["metrics"]["ok"] is False and r["metrics"]["error"] == "nothing is listening on port 9835"
    assert r["ollama"]["ok"] is False and r["ollama"]["error"] == "nothing is listening on port 11434"


def test_a_port_set_to_zero_is_not_asked():
    asked = []
    p = plugin(lambda url: asked.append(url) or NVIDIA_SMI, ollama_port=0)
    p.watch([{"id": "vm-1", "name": "llm", "ips": ["192.0.2.31"]}, {"id": "vm-2", "name": "quiet", "ips": []}])
    p.poll(1000.0)
    assert asked == ["http://192.0.2.31:9835/metrics"]                                # no Ollama, and nothing for a VM with no address
    assert p.reading("vm-1", 1001.0)["ollama"] == {"enabled": False, "port": 0, "ok": False, "error": "", "version": "", "ageS": None}
    assert p.reading("vm-2", 1001.0)["address"] == ""


def test_an_answer_that_is_not_an_exporter_is_said_so():
    p = plugin(lambda url: "<html>hello</html>")
    p.watch([{"id": "vm-1", "name": "llm", "ips": ["192.0.2.31"]}])
    p.poll(1000.0)
    r = p.reading("vm-1", 1001.0)
    assert r["metrics"]["error"] == "port 9835 answered, but not with graphics card metrics"
    assert r["ollama"]["error"] == "port 11434 answered, but not as Ollama does"


# ---------------------------------------------------------------------------------------------- on the map
def test_with_the_plugin_on_the_card_shows_its_load_and_what_is_wrong(settings):
    st, g = build(gpu_enabled=True)
    card, vm = node(g, "GeForce RTX 3060"), node(g, "llm-01")
    live = card["gpu"]["live"]
    assert 0 < live["util"] < 1 and live["memTotal"] == 12 * GB and live["tempC"] > 60 and len(live["spark"]) == 60
    assert card["gpu"]["source"]["metrics"]["exporter"] == "nvidia_gpu_exporter"
    e = next(e for e in g["edges"] if e["type"] == "gpu")
    assert e["traffic"]["level"] == live["util"] and e["traffic"]["idle"] is False and e["net"]["rateText"].endswith("% busy")
    assert e["gpu"]["util"] == live["util"] and "11 GB of 12 GB video memory in use" in e["details"]
    assert [m["name"] for m in vm["vm"]["gpu"]["models"]] == ["qwen2.5:14b", "llama3.1:8b"] and vm["vm"]["gpu"]["ollama"]["version"]
    t = titles(g)
    assert "GeForce RTX 3060's video memory is 93% full" in t
    assert "llm-01: qwen2.5:14b is running partly on the CPU (46% is in video memory)" in t
    assert card["risk"]["level"] == "warning" and vm["risk"]["level"] == "warning"
    top = g["estate"]["gpus"][0]
    assert top["read"] and top["util"] == live["util"] and top["models"] == 2 and top["vm"] == "llm-01"
    assert g["sources"]["plugins"]["gpu"]["answering"] == 1
    assert st.index().call_rows()                                                     # the attachments table still builds


def test_thresholds_are_settings_of_the_plugin(settings):
    _st, g = build(gpu_enabled=True, gpu_vram_warn_pct=95, gpu_temp_warn=60)
    t = titles(g)
    assert not any("video memory is" in x for x in t) and any(x.startswith("GeForce RTX 3060 is running at ") for x in t)


def test_a_card_with_no_exporter_answering_says_what_to_install(settings):
    from esxigalaxy.config import load_settings
    from esxigalaxy.graph import Builder
    from esxigalaxy.plugins import make
    from esxigalaxy.sample import SampleHost

    def refused(url):
        raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))

    snap = SampleHost().snapshot(1_800_000_000.0)
    llm = next(v for v in snap["vms"] if v["name"] == "llm-01")
    plugins = make()
    p = plugin(refused)
    plugins.active = [p]

    def graph():
        return Builder(load_settings({"mode": "sample"}), snap, history=None, sources={}, now=snap["at"], plugins=plugins).build()

    p.watch([{"id": llm["id"], "name": "llm-01", "ips": llm["ips"]}])
    assert not any("no readings" in x for x in titles(graph()))                       # nothing has been asked yet: say nothing
    p.poll(snap["at"])
    g = graph()
    f = next(f for f in g["findings"] if f["id"].startswith("platform:gpu-exporter:"))
    assert f["title"] == "GeForce RTX 3060 has no readings: no exporter answers in llm-01" and f["severity"] == "info"
    assert f["detail"] == f"{llm['ips'][0]}: nothing is listening on port 9835." and "nvidia_gpu_exporter" in f["fix"]
    assert node(g, "GeForce RTX 3060")["risk"]["level"] == "ok" and node(g, "GeForce RTX 3060")["gpu"]["live"] is None
    p.watch([{"id": llm["id"], "name": "llm-01", "ips": []}])
    p.poll(snap["at"])
    assert "GeForce RTX 3060 cannot be read: llm-01 reports no address" in titles(graph())


# ---------------------------------------------------------------------------------------------- the switch
def test_the_plugin_is_off_until_switched_on_from_settings(tmp_path):
    from esxigalaxy.main import create_app
    auth = {"Authorization": "Bearer s3cret-token"}
    env = {"ESXIGALAXY_MODE": "sample", "ESXIGALAXY_DATA_DIR": str(tmp_path), "ESXIGALAXY_SETTINGS_TOKEN": "s3cret-token"}

    def ready(c):
        for _ in range(100):
            if c.get("/readyz").status_code == 200:
                return
            time.sleep(0.05)

    with TestClient(create_app(environ=env)) as c:
        ready(c)
        assert c.get("/api/v1/module").json()["plugins"] == [{"id": "gpu", "title": "Graphics card readings", "summary": c.get(
            "/api/v1/plugins").json()["plugins"][0]["summary"]}]
        assert c.get("/api/v1/plugins").json()["plugins"][0]["enabled"] is False and c.get("/api/v1/meta").json()["plugins"][0]["enabled"] is False
        form = {f["name"]: f for f in c.get("/api/v1/settings", headers=auth).json()["fields"]}
        assert form["gpu_enabled"]["group"] == "Plugin: Graphics card readings" and form["gpu_enabled"]["value"] is False
        assert form["gpu_metrics_port"]["value"] == 9835 and form["gpu_ollama_port"]["value"] == 11434
        assert c.get("/api/v1/estate").json()["gpus"][0]["read"] is False
        saved = c.put("/api/v1/settings", headers=auth, json={"values": {"gpu_enabled": True}}).json()
        assert saved["saved"] and {f["name"]: f for f in saved["fields"]}["gpu_enabled"]["value"] is True
        for _ in range(100):                                                          # the new reading replaces the old one
            if c.get("/api/v1/plugins").json()["plugins"][0]["enabled"] and (c.get("/api/v1/estate").json()["gpus"] or [{}])[0].get("read"):
                break
            time.sleep(0.05)
        assert c.get("/api/v1/plugins").json()["plugins"][0]["enabled"] is True
        assert c.get("/api/v1/estate").json()["gpus"][0]["read"] is True
        detail = c.get("/api/v1/node", params={"id": "ext:gpu:0000-3b-00-0"}).json()
        assert any("video memory" in f["title"] for f in detail["findings"])
        assert c.get("/api/v1/workloads?sort=memMB&desc=true&limit=50").json()["total"] == 16
    with TestClient(create_app(environ=env)) as c:                                    # a restart keeps the switch
        ready(c)
        assert c.get("/api/v1/plugins").json()["plugins"][0]["enabled"] is True
