# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Graphics card readings: how busy a card is, from inside the VM that holds it.

The host knows which card it has and which VM holds it, and nothing more: a card handed whole to a
VM (passthrough) is driven by the guest, so its load, memory and temperature exist only in there.
This plugin reads them from two things that may be running in that VM, over plain HTTP:

    a metrics exporter      nvidia_gpu_exporter (port 9835) or NVIDIA's DCGM exporter (port 9400):
                            how busy the card is, video memory, temperature, power, fan
    an Ollama server        port 11434: which models are loaded and how much of each sits in
                            video memory (a model that does not fit runs partly on the CPU)

Only VMs that hold a card are asked, at the address VMware Tools reports for them (or the one
given in Settings), with a GET to a fixed path. Nothing is sent, nothing in the VM is changed,
and no login is used: both services answer anyone who can reach their port.
"""
from __future__ import annotations

import collections
import json
import logging
import math
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import zlib

from galaxy_core.plugins import Plugin
from galaxy_core.settings import Field

log = logging.getLogger(__name__)
MIB = 2**20
GB = 2**30
MAX_BODY = 2 * MIB            # an exporter's page is a few kilobytes; anything larger is not one
TIMEOUT = 3.0
WINDOW_S = 300                # "lately": what the average and the peak are taken over
KEEP = 360                    # samples kept per card (an hour at the default pace)
SPARK = 60                    # samples sent to the page for the small chart
STALE_ROUNDS = 3              # a reading older than this many rounds is no longer shown as current

# metric name -> (what it is, factor to our unit). Ratios are 0..1, memory is bytes.
METRICS = {
    "nvidia_smi_utilization_gpu_ratio": ("util", 1.0), "DCGM_FI_DEV_GPU_UTIL": ("util", 0.01), "DCGM_FI_DEV_GPU_UTIL_RATIO": ("util", 1.0),
    "nvidia_smi_memory_used_bytes": ("memUsed", 1.0), "DCGM_FI_DEV_FB_USED": ("memUsed", MIB), "DCGM_FI_DEV_FB_USED_BYTES": ("memUsed", 1.0),
    "nvidia_smi_memory_total_bytes": ("memTotal", 1.0), "DCGM_FI_DEV_FB_TOTAL": ("memTotal", MIB),
    "DCGM_FI_DEV_FB_CAPACITY_BYTES": ("memTotal", 1.0),
    "nvidia_smi_memory_free_bytes": ("memFree", 1.0), "DCGM_FI_DEV_FB_FREE": ("memFree", MIB), "DCGM_FI_DEV_FB_FREE_BYTES": ("memFree", 1.0),
    "nvidia_smi_memory_reserved_bytes": ("memReserved", 1.0), "DCGM_FI_DEV_FB_RESERVED": ("memReserved", MIB),
    "DCGM_FI_DEV_FB_RESERVED_BYTES": ("memReserved", 1.0),
    "nvidia_smi_temperature_gpu": ("tempC", 1.0), "DCGM_FI_DEV_GPU_TEMP": ("tempC", 1.0), "DCGM_FI_DEV_GPU_TEMP_CELSIUS": ("tempC", 1.0),
    "nvidia_smi_power_draw_watts": ("powerW", 1.0), "DCGM_FI_DEV_POWER_USAGE": ("powerW", 1.0), "DCGM_FI_DEV_BOARD_POWER_WATTS": ("powerW", 1.0),
    "nvidia_smi_fan_speed_ratio": ("fan", 1.0), "DCGM_FI_DEV_FAN_SPEED": ("fan", 0.01), "DCGM_FI_DEV_FAN_SPEED_RATIO": ("fan", 1.0),
}
LINE = re.compile(r"^([A-Za-z_:][A-Za-z0-9_:]*)(?:\{(.*)\})?\s+(\S+)")
LABEL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)="((?:[^"\\]|\\.)*)"')
ADDRESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,252}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):
        return None                               # an exporter never redirects; following one could lead anywhere


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def fetch_http(url: str, timeout: float = TIMEOUT) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "esxi-galaxy", "Accept": "text/plain, application/json"})
    with _OPENER.open(req, timeout=timeout) as resp:
        body = resp.read(MAX_BODY + 1)
    if len(body) > MAX_BODY:
        raise ValueError("the answer is far larger than an exporter's page")
    return body.decode("utf-8", "replace")


def why(err: Exception, port: int) -> str:
    """A fetch that failed, in words that say what to check."""
    reason = getattr(err, "reason", err)
    if isinstance(err, urllib.error.HTTPError):
        return f"port {port} answered with HTTP {err.code}"
    if isinstance(reason, ConnectionRefusedError):
        return f"nothing is listening on port {port}"
    if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason):
        return f"no answer from port {port} within {TIMEOUT:g} seconds"
    if isinstance(reason, socket.gaierror):
        return "the address could not be looked up"
    return str(reason) or type(err).__name__


def parse_metrics(text: str) -> tuple[list[dict], str]:
    """Prometheus text from a GPU exporter -> ([one dict per card, in the card's own order], exporter name)."""
    cards: dict[str, dict] = {}
    exporter = ""

    def card(labels: dict) -> dict:
        key = labels.get("uuid") or labels.get("UUID") or labels.get("gpu") or "0"
        return cards.setdefault(key, {"key": key, "name": "", "driver": "", "order": str(labels.get("gpu") or "")})

    for raw in text.splitlines():
        if not raw or raw[0] == "#":
            continue
        m = LINE.match(raw)
        if not m:
            continue
        name, labels = m.group(1), dict(LABEL.findall(m.group(2) or ""))
        if name == "nvidia_smi_gpu_info":
            c = card(labels)
            c.update(name=labels.get("name", "")[:80], driver=labels.get("driver_version", "")[:40],
                     order=labels.get("index") or labels.get("pci_bus_id") or c["order"])
            exporter = exporter or "nvidia_gpu_exporter"
            continue
        known = METRICS.get(name)
        if not known:
            continue
        try:
            value = float(m.group(3))
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        exporter = exporter or ("nvidia_gpu_exporter" if name.startswith("nvidia_smi_") else "DCGM exporter")
        c = card(labels)
        c[known[0]] = value * known[1]
        if labels.get("modelName") and not c["name"]:
            c["name"] = labels["modelName"][:80]
    out = []
    for c in sorted(cards.values(), key=lambda c: (c["order"], c["key"])):
        if "memTotal" not in c and "memUsed" in c and "memFree" in c:
            c["memTotal"] = c["memUsed"] + c["memFree"] + c.get("memReserved", 0.0)
        if "util" in c:
            c["util"] = max(0.0, min(1.0, c["util"]))
        if "fan" in c:
            c["fan"] = max(0.0, min(1.0, c["fan"]))
        row = {k: c.get(k) for k in ("key", "name", "driver", "util", "memUsed", "memTotal", "tempC", "powerW", "fan")}
        if any(row[k] is not None for k in ("util", "memUsed", "tempC", "powerW")):
            out.append(row)
    return out[:16], exporter


def parse_ollama(text: str, now: float) -> list[dict]:
    """Ollama's /api/ps -> the models it has loaded, biggest first."""
    data = json.loads(text)
    out = []
    for m in (data.get("models") if isinstance(data, dict) else None) or []:
        if not isinstance(m, dict):
            continue
        size, vram = _num(m.get("size")), _num(m.get("size_vram"))
        details = m.get("details") if isinstance(m.get("details"), dict) else {}
        out.append({"name": str(m.get("name") or m.get("model") or "")[:80], "size": size, "vram": min(vram, size) if size else vram,
                    "vramShare": round(min(1.0, vram / size), 3) if size else None,
                    "params": str(details.get("parameter_size") or "")[:16], "quant": str(details.get("quantization_level") or "")[:16],
                    "context": int(_num(m.get("context_length"))) or None, "expiresS": _until(m.get("expires_at"), now)})
    return sorted(out, key=lambda m: -m["size"])[:32]


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0 else 0.0


def _until(stamp, now: float) -> int | None:
    """Seconds until an RFC 3339 time, as Ollama writes them (nanoseconds, any offset)."""
    from datetime import datetime
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        when = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", stamp.replace("Z", "+00:00")))
    except ValueError:
        return None
    left = when.timestamp() - now
    return int(left) if -86400 < left < 10 * 365 * 86400 else None      # "never unload" is written as a far-off year


def parse_addresses(text: str) -> dict[str, str]:
    """"VM name = address" per line -> {lower-case VM name: address}. Anything else on a line is skipped."""
    out = {}
    for line in (text or "").splitlines():
        name, sep, addr = line.partition("=")
        if sep and name.strip() and ADDRESS.fullmatch(addr.strip()):
            out[name.strip().lower()] = addr.strip()
    return out


class GpuReadings(Plugin):
    id = "gpu"
    title = "Graphics card readings"
    summary = ("Reads how busy each graphics card is from inside the VM that holds it (a metrics exporter running there), "
               "and which models an Ollama server in that VM has loaded.")
    fields = [
        Field("gpu_metrics_port", kind="int", default=9835, minimum=0, label="Exporter port",
              help="Where the GPU metrics exporter listens inside the VM: 9835 for nvidia_gpu_exporter, 9400 for NVIDIA's "
                   "DCGM exporter. 0 does not ask."),
        Field("gpu_ollama_port", kind="int", default=11434, minimum=0, label="Ollama port",
              help="Where an Ollama server listens inside the VM, to list the models it has loaded. 0 does not ask."),
        Field("gpu_addresses", kind="text", label="VM addresses",
              help="Only when a VM reports no address, or the wrong one: one per line, as VM name = address."),
        Field("gpu_poll_seconds", kind="int", default=10, minimum=5, label="Read every (seconds)", advanced=True,
              help="A card's load comes in bursts, so it is read more often than the host."),
        Field("gpu_vram_warn_pct", kind="int", default=90, minimum=1, label="Video memory warning at (% used)", advanced=True),
        Field("gpu_temp_warn", kind="int", default=85, minimum=1, label="Temperature warning at (°C)", advanced=True),
    ]

    def __init__(self, settings, ctx, fetch=fetch_http):
        super().__init__(settings, ctx)
        self.fetch = fetch
        self.sample = getattr(ctx, "mode", "live") == "sample"
        self.metrics_port, self.ollama_port = settings.metrics_port, settings.ollama_port
        self.poll_seconds = settings.poll_seconds
        self.addresses = parse_addresses(settings.addresses)
        self.started = time.time()
        self._lock = threading.Lock()
        self._targets: dict[str, dict] = {}                 # VM id -> {id, name, address}
        self._state: dict[str, dict] = {}                   # VM id -> what the last round learnt
        self._history: dict[tuple, collections.deque] = {}  # (VM id, card key) -> (time, util)
        self._stop = threading.Event()
        self._wake = threading.Event()

    # ------------------------------------------------------------------ what to read
    def address_of(self, name: str, ips: list[str]) -> str:
        given = self.addresses.get((name or "").lower())
        if given:
            return given
        return next((ip for ip in ips or [] if ADDRESS.fullmatch(ip) and not ip.startswith(("127.", "169.254."))), "")

    def watch(self, vms: list[dict]) -> None:
        """The running VMs that hold a card: [{id, name, ips}]. Called with every reading of the host."""
        targets = {v["id"]: {"id": v["id"], "name": v["name"], "address": self.address_of(v["name"], v.get("ips") or [])} for v in vms}
        with self._lock:
            fresh = any(t["address"] and (self._targets.get(i) or {}).get("address") != t["address"] for i, t in targets.items())
            self._targets = targets
            for gone in [k for k in self._state if k not in targets]:
                del self._state[gone]
            for key in [k for k in self._history if k[0] not in targets]:
                del self._history[key]
        if fresh:
            self._wake.set()                                # a VM that just appeared is read now, not a round later

    # ------------------------------------------------------------------ reading
    def start(self) -> None:
        if not self.sample:
            threading.Thread(target=self._loop, name="gpu-readings", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll()
            except Exception:  # noqa: BLE001 - a bad answer from one VM must not end the readings
                log.exception("reading the graphics cards failed")
            self._wake.wait(self.poll_seconds)
            self._wake.clear()

    def _get(self, address: str, port: int, path: str) -> tuple[str | None, str]:
        try:
            return self.fetch(f"http://{address}:{port}{path}"), ""
        except Exception as err:  # noqa: BLE001 - whatever went wrong is reported, in words
            return None, why(err, port)

    def poll(self, now: float | None = None) -> None:
        """One round: ask every watched VM."""
        with self._lock:
            targets = list(self._targets.values())
        for t in targets:
            now_t = now or time.time()
            st = {"address": t["address"], "at": now_t, "cards": None, "exporter": "", "metricsError": "", "models": None,
                  "ollamaError": "", "ollamaVersion": ""}
            if t["address"] and self.metrics_port:
                body, st["metricsError"] = self._get(t["address"], self.metrics_port, "/metrics")
                if body is not None:
                    cards, st["exporter"] = parse_metrics(body)
                    if cards:
                        st["cards"] = cards
                    else:
                        st["metricsError"] = f"port {self.metrics_port} answered, but not with graphics card metrics"
            if t["address"] and self.ollama_port:
                body, st["ollamaError"] = self._get(t["address"], self.ollama_port, "/api/ps")
                if body is not None:
                    try:
                        st["models"] = parse_ollama(body, now_t)
                    except (ValueError, TypeError):
                        st["ollamaError"] = f"port {self.ollama_port} answered, but not as Ollama does"
            with self._lock:
                prev = self._state.get(t["id"]) or {}
                if st["models"] is not None:
                    st["ollamaVersion"] = prev.get("ollamaVersion", "")
                # The last good reading stays on show for a few rounds, so one missed answer does not blank the card.
                for part, at in (("cards", "cardsAt"), ("models", "modelsAt")):
                    if st[part] is not None:
                        st[at] = now_t
                    elif prev.get(part) is not None and now_t - prev.get(at, 0) <= STALE_ROUNDS * self.poll_seconds:
                        st[part], st[at] = prev[part], prev[at]
                self._state[t["id"]] = st
                for c in (st["cards"] or []) if st.get("cardsAt") == now_t else []:
                    if c.get("util") is not None:
                        self._history.setdefault((t["id"], c["key"]), collections.deque(maxlen=KEEP)).append((now_t, c["util"]))
            if st["models"] is not None and not st["ollamaVersion"]:
                body, _err = self._get(t["address"], self.ollama_port, "/api/version")
                try:
                    version = str(json.loads(body).get("version", ""))[:24] if body else ""
                except (ValueError, AttributeError):
                    version = ""
                with self._lock:
                    if self._state.get(t["id"]) is st:
                        st["ollamaVersion"] = version

    # ------------------------------------------------------------------ what the module asks
    def reading(self, vm_id: str, now: float | None = None) -> dict | None:
        """What is known about the cards in one VM, or None when the VM is not being watched."""
        now = now or time.time()
        with self._lock:
            target = self._targets.get(vm_id)
            if target is None:
                return None
            if self.sample:
                return _sample(target, now)
            st = dict(self._state.get(vm_id) or {})
            history = {k[1]: list(v) for k, v in self._history.items() if k[0] == vm_id}
        waiting = not st
        cards = []
        for c in st.get("cards") or []:
            past = history.get(c["key"]) or []
            recent = [u for at, u in past if now - at <= WINDOW_S]
            cards.append({**c, "utilAvg": round(sum(recent) / len(recent), 4) if recent else None,
                          "utilPeak": round(max(recent), 4) if recent else None, "windowS": WINDOW_S,
                          "spark": [round(u, 3) for _at, u in past[-SPARK:]], "sparkS": self.poll_seconds})
        return {
            "address": target["address"], "waiting": waiting,
            "metrics": {"enabled": bool(self.metrics_port), "port": self.metrics_port, "ok": bool(cards), "exporter": st.get("exporter", ""),
                        "error": "" if cards else st.get("metricsError", ""),
                        "ageS": round(now - st["cardsAt"], 1) if st.get("cardsAt") else None},
            "ollama": {"enabled": bool(self.ollama_port), "port": self.ollama_port, "ok": st.get("models") is not None,
                       "error": "" if st.get("models") is not None else st.get("ollamaError", ""), "version": st.get("ollamaVersion", ""),
                       "ageS": round(now - st["modelsAt"], 1) if st.get("modelsAt") else None},
            "cards": cards, "models": st.get("models") or [],
        }

    def source(self) -> dict:
        with self._lock:
            targets, state = list(self._targets.values()), dict(self._state)
        if self.sample:
            return {"vms": len(targets), "answering": len(targets), "models": 2 * len(targets), "sample": True}
        return {"vms": len(targets), "answering": sum(1 for t in targets if (state.get(t["id"]) or {}).get("cards")),
                "models": sum(len((state.get(t["id"]) or {}).get("models") or []) for t in targets),
                "pollSeconds": self.poll_seconds}

    # ------------------------------------------------------------------ findings
    def diagnose(self, d) -> None:
        from ..graph import gb
        where = "Settings > ESXi > Plugin: Graphics card readings"
        vram_warn, temp_warn = self.settings.vram_warn_pct, self.settings.temp_warn
        nodes = d.b.nodes
        for n in [x for x in nodes.values() if x.get("gpu")]:
            g = n["gpu"]
            live = g.get("live")
            if live and live.get("memTotal") and live.get("memUsed") is not None:
                used = live["memUsed"] / live["memTotal"] * 100
                if used >= vram_warn:
                    models = [m for v in g["vms"] for m in ((nodes.get(v["id"]) or {}).get("vm", {}).get("gpu") or {}).get("models", [])]
                    held = ", ".join(f"{m['name']} ({gb(m['vram'])})" for m in models[:4] if m["vram"])
                    d.add("capacity", f"vram:{n['id']}", f"{n['name']}'s video memory is {used:.0f}% full",
                          subject=n["id"], weight=0.45 if used >= 98 else 0.3,
                          detail=f"{gb(live['memUsed'])} of {gb(live['memTotal'])} is in use." + (f" Loaded models: {held}." if held else ""),
                          cause="Whatever is loaded next has no room on the card. A model that does not fit is split with the "
                                "CPU and ordinary memory, and answers many times slower.",
                          fix="Unload models that are not in use, or run a smaller or more tightly quantised one.")
            if live and live.get("tempC") is not None and live["tempC"] >= temp_warn:
                hot = live["tempC"] >= temp_warn + 10
                d.add("performance", f"gpu-temp:{n['id']}", f"{n['name']} is running at {live['tempC']:.0f} °C",
                      subject=n["id"], weight=0.65 if hot else 0.4,
                      detail=f"The warning level is {temp_warn} °C."
                             + (f" It is drawing {live['powerW']:.0f} W" if live.get("powerW") is not None else "")
                             + (f" with its fan at {live['fan'] * 100:.0f}%." if live.get("fan") is not None else
                                "." if live.get("powerW") is not None else ""),
                      cause="A card this hot slows itself down to protect itself, and heat shortens its life.",
                      fix="Check the fans and the airflow through the host's case, and clean out dust.")
            src = g.get("source")
            if src and src["metrics"]["enabled"] and not live and not src.get("waiting"):
                vm = next((v for v in g["vms"] if v["on"]), None)
                if not src["address"]:
                    d.add("platform", f"gpu-address:{n['id']}", f"{n['name']} cannot be read: {vm['name'] if vm else 'its VM'} reports no address",
                          subject=n["id"], severity="info", weight=0,
                          detail="VMware Tools has not told the host which address the VM uses.",
                          cause="Readings come from inside the VM, so its address is needed.",
                          fix=f"Start VMware Tools in the VM, or give its address under {where} > VM addresses.")
                else:
                    d.add("platform", f"gpu-exporter:{n['id']}", f"{n['name']} has no readings: no exporter answers in {vm['name'] if vm else 'its VM'}",
                          subject=n["id"], severity="info", weight=0,
                          detail=f"{src['address']}: {src['metrics']['error'] or 'no answer yet'}.",
                          cause="The card is handed whole to the VM, so only something running inside the VM can say how busy it "
                                "is. This plugin reads a metrics exporter there.",
                          fix="Install nvidia_gpu_exporter in the VM (the ESXi module's README has the steps), or set the port your "
                              f"exporter uses under {where}.")
        for n in [x for x in nodes.values() if x["kind"] == "workload" and (x.get("vm") or {}).get("gpu")]:
            for m in n["vm"]["gpu"].get("models") or []:
                share = m.get("vramShare")
                if share is not None and share < 0.98 and m["size"] >= 256 * MIB:
                    d.add("performance", f"gpu-split:{n['id']}:{m['name']}",
                          f"{n['name']}: {m['name']} is running partly on the CPU ({share * 100:.0f}% is in video memory)",
                          subject=n["id"], weight=0.35 if share >= 0.5 else 0.45,
                          detail=f"The model takes {gb(m['size'])} loaded; {gb(m['vram'])} of it is on the card and "
                                 f"{gb(m['size'] - m['vram'])} in ordinary memory.",
                          cause="It did not fit in the video memory that was free when it loaded. Every answer then passes "
                                "through the CPU for part of the work, which is many times slower than the card.",
                          fix="Unload other models first, use a smaller or more tightly quantised version, or lower its context length.")


# ---------------------------------------------------------------------------------------------- made-up readings
def _wave(key: str, now: float, period: float) -> float:
    return math.sin(now / period * math.tau + (zlib.crc32(key.encode()) % 1000) / 1000 * math.tau)


def _sample(target: dict, now: float) -> dict:
    """Readings for the sample host: a 12 GB card that is nearly full, with one model that did not fit."""
    key = target["id"]
    util = max(0.02, min(0.99, 0.56 + 0.3 * _wave(key, now, 70) + 0.1 * _wave(key + "b", now, 13)))
    spark = [round(max(0.02, min(0.99, 0.56 + 0.3 * _wave(key, now - k * 10, 70) + 0.1 * _wave(key + "b", now - k * 10, 13))), 3)
             for k in range(SPARK - 1, -1, -1)]
    recent = spark[-(WINDOW_S // 10):]
    models = [{"name": "qwen2.5:14b", "size": int(10.3 * GB), "vram": int(4.7 * GB), "vramShare": 0.456, "params": "14.8B", "quant": "Q4_K_M",
               "context": 8192, "expiresS": 240},
              {"name": "llama3.1:8b", "size": int(6.2 * GB), "vram": int(6.2 * GB), "vramShare": 1.0, "params": "8.0B", "quant": "Q4_K_M",
               "context": 4096, "expiresS": 95}]
    return {
        "address": target["address"], "waiting": False,
        "metrics": {"enabled": True, "port": 9835, "ok": True, "exporter": "nvidia_gpu_exporter", "error": "", "ageS": 4.0},
        "ollama": {"enabled": True, "port": 11434, "ok": True, "error": "", "version": "0.5.7", "ageS": 4.0},
        "cards": [{"key": "sample", "name": "NVIDIA GeForce RTX 3060", "driver": "550.120", "util": round(util, 3),
                   "memUsed": int(11.2 * GB), "memTotal": 12 * GB, "tempC": round(66 + 9 * util), "powerW": round(38 + 132 * util),
                   "fan": round(0.3 + 0.45 * util, 2), "utilAvg": round(sum(recent) / len(recent), 4), "utilPeak": max(recent),
                   "windowS": WINDOW_S, "spark": spark, "sparkS": 10}],
        "models": models,
    }
