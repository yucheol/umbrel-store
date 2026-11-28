#!/usr/bin/env python3
"""Toon Crawler - personal webtoon episode archiver.

Paste a series page URL from a Gnuboard-based toon site (11toon family),
pick episodes, and they are saved as CBZ files - into the granted
library folder when one is set (so Komga sees them right away),
otherwise into the app data folder.

Standard library only. No third-party packages.
"""
import json
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    # Browser-impersonating HTTP client: some toon sites reset the
    # connection when the TLS fingerprint looks like plain Python.
    from curl_cffi import CurlOpt, requests as _cffi
except Exception:
    _cffi = None
    CurlOpt = None

DATA_DIR = os.environ.get("DATA_DIR", "/data")
LIBRARY_DIR = os.environ.get("LIBRARY_DIR", "")
PORT = int(os.environ.get("PORT", "8099"))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

JOBS = {}
JOBS_LOCK = threading.Lock()


# ---------------------------------------------------------------- helpers

_DNS_CACHE = {}
_DNS_TTL = 600


def resolve_entries(url):
    """libcurl's own resolver (c-ares) gets SERVFAIL from the Docker
    embedded DNS in some setups, while the system resolver works.
    Resolve here and hand the addresses to libcurl via CURLOPT_RESOLVE
    so it never has to ask DNS itself."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    if not host:
        return None
    now = time.time()
    cached = _DNS_CACHE.get(host)
    if cached and now - cached[0] < _DNS_TTL:
        return cached[1]
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET,
                                   socket.SOCK_STREAM)
    except Exception:
        return None
    entries = []
    for info in infos:
        entry = f"{host}:{port}:{info[4][0]}"
        if entry not in entries:
            entries.append(entry)
    if not entries:
        return None
    _DNS_CACHE[host] = (now, entries)
    return entries


def fetch_bytes(url, referer=None, timeout=30):
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    if _cffi is not None:
        options = {}
        entries = resolve_entries(url)
        if entries:
            options[CurlOpt.RESOLVE] = entries
        resp = _cffi.get(url, headers=headers, impersonate="chrome",
                         timeout=timeout, curl_options=options)
        resp.raise_for_status()
        return resp.content
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_text(url, referer=None):
    return fetch_bytes(url, referer=referer).decode("utf-8", "replace")


def sanitize(name):
    name = re.sub(r'[\\/:*?"<>|]', "_", name).strip()
    return name or "untitled"


def download_root():
    """Where finished CBZs go: the granted library folder when it is
    mounted (folderAccess), else the app data folder."""
    if LIBRARY_DIR and os.path.isdir(LIBRARY_DIR):
        return LIBRARY_DIR
    return DATA_DIR


def is_image(data):
    return (
        data[:2] == b"\xff\xd8"                       # jpeg
        or data[:4] == b"\x89PNG"                     # png
        or data[:4] == b"GIF8"                        # gif
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


# ---------------------------------------------------------------- parsing

def parse_episodes(series_url):
    """Return (series_title, [ {title, url, date}, ... ]) oldest first."""
    html = fetch_text(series_url)
    parts = urllib.parse.urlsplit(series_url)
    base = f"{parts.scheme}://{parts.netloc}"

    episodes = []
    seen = set()
    for m in re.finditer(r"location\.href='\./board\.php\?([^']+)'", html):
        qs = m.group(1).replace("&amp;", "&")
        params = dict(urllib.parse.parse_qsl(qs))
        wr_id = params.get("wr_id")
        if not wr_id or wr_id in seen:
            continue
        seg = html[m.end():m.end() + 2500]
        t = re.search(r'episode-title[^>]*>([^<]+)</div>', seg)
        d = re.search(r'free-date[^>]*>([^<]+)', seg)
        if not t:
            continue
        seen.add(wr_id)
        url = base + "/bbs/board.php?" + urllib.parse.urlencode(params)
        episodes.append({
            "title": t.group(1).strip(),
            "url": url,
            "date": d.group(1).strip() if d else "",
        })

    if not episodes:
        raise ValueError("회차 목록을 찾지 못했습니다. 작품 페이지 주소가 맞는지 확인해 주세요.")

    def ep_no(ep):
        m = re.search(r"(\d+)\s*화", ep["title"])
        return int(m.group(1)) if m else 0

    episodes.sort(key=ep_no)
    series_title = re.sub(r"\s*\d+\s*화.*$", "", episodes[0]["title"]).strip()
    if not series_title:
        series_title = "제목 없음"
    return series_title, episodes


def parse_image_lists(episode_url):
    """Return (primary_urls, mirror_urls) from the episode page."""
    html = fetch_text(episode_url)

    def extract(var):
        m = re.search(r"var\s+" + var + r"\s*=\s*\[(.*?)\];", html, re.S)
        if not m:
            return []
        urls = []
        for u in re.findall(r'"([^"]+)"', m.group(1)):
            if u.startswith("//"):
                u = "https:" + u
            urls.append(u)
        return urls

    return extract("img_list"), extract("img_list_2")


# ---------------------------------------------------------------- download

def download_episode(job, series_title, ep):
    item = {"title": ep["title"], "state": "받는 중", "detail": ""}
    job["items"].append(item)

    series_dir = os.path.join(download_root(), sanitize(series_title))
    os.makedirs(series_dir, exist_ok=True)
    cbz_path = os.path.join(series_dir, sanitize(ep["title"]) + ".cbz")
    if os.path.exists(cbz_path):
        item["state"] = "이미 있음"
        return

    primary, mirror = parse_image_lists(ep["url"])
    if not primary and not mirror:
        item["state"] = "실패"
        item["detail"] = "이미지 목록을 찾지 못함"
        return
    if not primary:
        primary = mirror

    tmp_dir = os.path.join(DATA_DIR, ".tmp", f"{job['id']}-{abs(hash(ep['url'])) % 99999}")
    os.makedirs(tmp_dir, exist_ok=True)
    total = len(primary)
    try:
        for i, url in enumerate(primary):
            ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1] or ".jpg"
            dest = os.path.join(tmp_dir, f"{i + 1:03d}{ext}")
            data = None
            for attempt in range(3):
                for candidate in (url, mirror[i] if i < len(mirror) else None):
                    if not candidate:
                        continue
                    try:
                        got = fetch_bytes(candidate, referer=ep["url"], timeout=30)
                        if len(got) > 3000 and is_image(got):
                            data = got
                            break
                    except Exception:
                        pass
                if data:
                    break
                time.sleep(1.0)
            if not data:
                raise RuntimeError(f"{i + 1}번째 이미지를 받지 못함")
            with open(dest, "wb") as f:
                f.write(data)
            item["detail"] = f"{i + 1}/{total}장"
            time.sleep(0.25)

        tmp_cbz = cbz_path + ".part"
        with zipfile.ZipFile(tmp_cbz, "w", zipfile.ZIP_STORED) as z:
            for name in sorted(os.listdir(tmp_dir)):
                z.write(os.path.join(tmp_dir, name), name)
        os.replace(tmp_cbz, cbz_path)
        item["state"] = "완료"
        item["detail"] = f"{total}장"
    except Exception as e:
        item["state"] = "실패"
        item["detail"] = str(e)
    finally:
        try:
            for name in os.listdir(tmp_dir):
                os.remove(os.path.join(tmp_dir, name))
            os.rmdir(tmp_dir)
        except OSError:
            pass


def run_job(job, series_title, episodes):
    job["status"] = "진행 중"
    for ep in episodes:
        download_episode(job, series_title, ep)
    job["status"] = "끝"


def list_library():
    out = []
    root = download_root()
    if not os.path.isdir(root):
        return out
    for series in sorted(os.listdir(root)):
        sdir = os.path.join(root, series)
        if series.startswith(".") or not os.path.isdir(sdir):
            continue
        files = []
        for name in sorted(os.listdir(sdir)):
            if name.endswith(".cbz"):
                files.append({
                    "name": name,
                    "size": os.path.getsize(os.path.join(sdir, name)),
                })
        if files:
            out.append({"series": series, "files": files})
    return out


# ---------------------------------------------------------------- web UI

UI = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>툰 크롤러</title>
<style>
  body { font-family: -apple-system, "Segoe UI", sans-serif; margin: 0; background: #14161a; color: #e8eaed; }
  main { max-width: 760px; margin: 0 auto; padding: 20px 16px 48px; }
  h1 { font-size: 22px; margin: 8px 0 4px; }
  p.sub { color: #9aa0a6; margin: 0 0 20px; font-size: 14px; }
  .row { display: flex; gap: 8px; }
  input[type=text] { flex: 1; padding: 11px 12px; border-radius: 8px; border: 1px solid #3c4043; background: #1f2126; color: #e8eaed; font-size: 15px; }
  button { padding: 11px 16px; border: 0; border-radius: 8px; background: #f5a623; color: #14161a; font-weight: 700; font-size: 15px; cursor: pointer; }
  button:disabled { opacity: .45; cursor: default; }
  button.ghost { background: #2b2e34; color: #e8eaed; font-weight: 500; }
  h2 { font-size: 17px; margin: 26px 0 10px; }
  .ep { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-bottom: 1px solid #26292f; }
  .ep input { width: 19px; height: 19px; }
  .ep .t { flex: 1; }
  .ep .d { color: #9aa0a6; font-size: 13px; }
  .bar { display: flex; gap: 8px; margin: 12px 0; align-items: center; }
  .msg { color: #f5a623; font-size: 14px; min-height: 20px; }
  .job div { padding: 5px 0; border-bottom: 1px solid #26292f; font-size: 14px; }
  .st { color: #9aa0a6; }
  .file { display: flex; gap: 10px; padding: 6px 0; border-bottom: 1px solid #26292f; font-size: 14px; }
  .file a { color: #f5a623; text-decoration: none; }
  .file .sz { color: #9aa0a6; margin-left: auto; }
</style>
</head>
<body>
<main>
  <h1>툰 크롤러</h1>
  <p class="sub">작품 페이지 주소를 넣으면 회차 목록을 불러오고, 고른 회차를 CBZ로 받아 둡니다.</p>
  <p class="sub" id="storage"></p>
  <div class="row">
    <input type="text" id="url" placeholder="작품 페이지 주소 (예: https://www.11toon144.com/bbs/board.php?...)">
    <button id="load">회차 불러오기</button>
  </div>
  <div class="msg" id="msg"></div>

  <div id="epwrap" style="display:none">
    <h2 id="seriesTitle"></h2>
    <div class="bar">
      <button class="ghost" id="all">전체 선택</button>
      <button class="ghost" id="none">전체 해제</button>
      <span class="st" id="count"></span>
    </div>
    <div id="eps"></div>
    <div class="bar">
      <button id="down">선택 회차 받기</button>
    </div>
  </div>

  <div id="jobwrap" style="display:none">
    <h2>다운로드</h2>
    <div class="job" id="job"></div>
  </div>

  <h2>받은 만화</h2>
  <div id="lib"></div>
</main>
<script>
let episodes = [], seriesTitle = "", timer = null;
const $ = id => document.getElementById(id);

async function loadInfo() {
  try {
    const r = await fetch("api/info");
    const info = await r.json();
    $("storage").textContent = info.storage === "library"
      ? "저장 위치: 라이브러리 폴더 (Komga와 같은 폴더에 바로 저장해요)"
      : "저장 위치: 앱 내부 폴더 - 앱 설정에서 라이브러리 폴더 접근을 허용하면 그쪽에 저장해요.";
  } catch (e) {}
}

async function loadLib() {
  const r = await fetch("api/library");
  const lib = await r.json();
  $("lib").innerHTML = lib.length ? "" : '<p class="st">아직 받은 만화가 없습니다.</p>';
  for (const s of lib) {
    const h = document.createElement("h3");
    h.textContent = s.series; h.style.margin = "14px 0 4px"; h.style.fontSize = "15px";
    $("lib").appendChild(h);
    for (const f of s.files) {
      const d = document.createElement("div"); d.className = "file";
      const a = document.createElement("a");
      a.href = "api/file?path=" + encodeURIComponent(s.series + "/" + f.name);
      a.textContent = f.name;
      const sz = document.createElement("span"); sz.className = "sz";
      sz.textContent = (f.size / 1048576).toFixed(1) + " MB";
      d.append(a, sz); $("lib").appendChild(d);
    }
  }
}

$("load").onclick = async () => {
  const url = $("url").value.trim();
  if (!url) return;
  $("msg").textContent = "회차 목록을 불러오는 중...";
  $("load").disabled = true;
  try {
    const r = await fetch("api/episodes", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ url }) });
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || "실패");
    seriesTitle = data.series_title; episodes = data.episodes;
    $("seriesTitle").textContent = seriesTitle + " (" + episodes.length + "화)";
    $("eps").innerHTML = "";
    episodes.forEach((ep, i) => {
      const d = document.createElement("label"); d.className = "ep";
      d.innerHTML = '<input type="checkbox" value="' + i + '"><span class="t"></span><span class="d"></span>';
      d.querySelector(".t").textContent = ep.title;
      d.querySelector(".d").textContent = ep.date;
      $("eps").appendChild(d);
    });
    $("epwrap").style.display = "block";
    $("msg").textContent = "";
    updateCount();
  } catch (e) {
    $("msg").textContent = "오류: " + e.message;
  }
  $("load").disabled = false;
};

function checkedIdx() {
  return [...document.querySelectorAll("#eps input:checked")].map(x => +x.value);
}
function updateCount() { $("count").textContent = checkedIdx().length + "개 선택"; }
document.addEventListener("change", e => { if (e.target.closest("#eps")) updateCount(); });
$("all").onclick = () => { document.querySelectorAll("#eps input").forEach(x => x.checked = true); updateCount(); };
$("none").onclick = () => { document.querySelectorAll("#eps input").forEach(x => x.checked = false); updateCount(); };

$("down").onclick = async () => {
  const sel = checkedIdx().map(i => episodes[i]);
  if (!sel.length) { $("msg").textContent = "받을 회차를 골라 주세요."; return; }
  const r = await fetch("api/download", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ series_title: seriesTitle, episodes: sel }) });
  const data = await r.json();
  $("jobwrap").style.display = "block";
  clearInterval(timer);
  timer = setInterval(() => poll(data.job_id), 1500);
  poll(data.job_id);
};

async function poll(id) {
  const r = await fetch("api/jobs/" + id);
  const job = await r.json();
  $("job").innerHTML = "";
  for (const it of job.items) {
    const d = document.createElement("div");
    d.innerHTML = '<span class="t"></span> <span class="st"></span>';
    d.querySelector(".t").textContent = it.title;
    d.querySelector(".st").textContent = "- " + it.state + (it.detail ? " (" + it.detail + ")" : "");
    $("job").appendChild(d);
  }
  if (job.status === "끝") { clearInterval(timer); loadLib(); }
}
loadLib();
loadInfo();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/":
            body = UI.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/info":
            active = bool(LIBRARY_DIR) and os.path.isdir(LIBRARY_DIR)
            self.send_json({"storage": "library" if active else "local"})
        elif parsed.path == "/api/library":
            self.send_json(list_library())
        elif parsed.path.startswith("/api/jobs/"):
            job_id = parsed.path.rsplit("/", 1)[-1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if job:
                self.send_json(job)
            else:
                self.send_json({"error": "작업을 찾지 못했습니다."}, 404)
        elif parsed.path == "/api/file":
            qs = urllib.parse.parse_qs(parsed.query)
            rel = (qs.get("path") or [""])[0]
            root = download_root()
            full = os.path.normpath(os.path.join(root, rel))
            if not full.startswith(os.path.normpath(root)) or not os.path.isfile(full):
                self.send_json({"error": "파일이 없습니다."}, 404)
                return
            size = os.path.getsize(full)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition",
                             "attachment; filename*=UTF-8''" + urllib.parse.quote(os.path.basename(full)))
            self.send_header("Content-Length", str(size))
            self.end_headers()
            with open(full, "rb") as f:
                while True:
                    chunk = f.read(262144)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        try:
            if parsed.path == "/api/episodes":
                data = self.read_json()
                title, episodes = parse_episodes(data["url"].strip())
                self.send_json({"series_title": title, "episodes": episodes})
            elif parsed.path == "/api/download":
                data = self.read_json()
                job_id = str(int(time.time() * 1000))
                job = {"id": job_id, "status": "대기", "items": []}
                with JOBS_LOCK:
                    JOBS[job_id] = job
                t = threading.Thread(
                    target=run_job,
                    args=(job, data["series_title"], data["episodes"]),
                    daemon=True,
                )
                t.start()
                self.send_json({"job_id": job_id})
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)


if __name__ == "__main__":
    os.makedirs(DATA_DIR, exist_ok=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"toon-crawler listening on :{PORT}, data dir {DATA_DIR}, download root {download_root()}", flush=True)
    server.serve_forever()
