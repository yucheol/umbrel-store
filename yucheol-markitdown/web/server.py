"""MarkItDown web converter - a tiny single-file web UI around Microsoft MarkItDown.

Upload a file (or give a URL) and get Markdown back. No accounts, no storage:
uploads are converted in memory/temp and discarded.
"""
import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from markitdown import MarkItDown

MAX_BYTES = 100 * 1024 * 1024  # 100 MB

app = FastAPI(title="MarkItDown")
_md = MarkItDown()

PAGE = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MarkItDown 변환기</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: -apple-system, "Segoe UI", "Malgun Gothic", sans-serif;
         max-width: 860px; margin: 24px auto; padding: 0 16px; line-height: 1.5; }
  h1 { font-size: 22px; margin-bottom: 4px; }
  .sub { opacity: .75; font-size: 14px; margin-bottom: 20px; }
  #drop { border: 2px dashed #8a8f98; border-radius: 12px; padding: 28px 16px;
          text-align: center; cursor: pointer; }
  #drop.over { border-color: #2f6fed; background: rgba(47,111,237,.08); }
  #fname { margin-top: 8px; font-size: 14px; opacity: .85; }
  .row { display: flex; gap: 8px; margin-top: 14px; }
  input[type=url] { flex: 1; padding: 10px; border-radius: 8px; border: 1px solid #8a8f98; }
  button { padding: 10px 18px; border: 0; border-radius: 8px; background: #2f6fed;
           color: #fff; font-size: 15px; cursor: pointer; }
  button:disabled { opacity: .5; cursor: wait; }
  button.ghost { background: transparent; color: inherit; border: 1px solid #8a8f98; }
  #status { margin: 14px 0 6px; font-size: 14px; min-height: 20px; }
  textarea { width: 100%; height: 46vh; padding: 12px; border-radius: 8px;
             border: 1px solid #8a8f98; font-family: ui-monospace, Consolas, monospace;
             font-size: 13px; box-sizing: border-box; }
  .hint { font-size: 13px; opacity: .7; margin-top: 16px; }
</style>
</head>
<body>
<h1>MarkItDown 변환기</h1>
<div class="sub">문서·파일을 마크다운 텍스트로 바꿔요. (Microsoft MarkItDown)</div>

<div id="drop">파일을 여기로 끌어다 놓거나, 눌러서 선택하세요
  <div id="fname"></div>
</div>
<input type="file" id="file" hidden>

<div class="row">
  <input type="url" id="url" placeholder="또는 웹 주소(URL)를 붙여넣기 — https://...">
</div>
<div class="row">
  <button id="go">변환하기</button>
  <button id="dl" class="ghost" disabled>결과 다운로드 (.md)</button>
  <button id="cp" class="ghost" disabled>결과 복사</button>
</div>

<div id="status"></div>
<textarea id="out" readonly placeholder="변환 결과가 여기에 나와요"></textarea>

<div class="hint">
지원: PDF, Word, Excel, PowerPoint, HTML, 텍스트/CSV/JSON/XML, EPUB, 이미지(EXIF 정보),
오디오(음성 전사), ZIP, 유튜브 주소 등.<br>
이미지 속 글자 읽기(OCR)나 그림 설명은 이 앱에 포함돼 있지 않아요 — 이미지는 촬영 정보(EXIF)만 추출돼요.<br>
올린 파일은 변환 후 바로 지워지고, 어디에도 저장되지 않아요.
</div>

<script>
const drop = document.getElementById('drop'), fileEl = document.getElementById('file'),
      fname = document.getElementById('fname'), urlEl = document.getElementById('url'),
      go = document.getElementById('go'), dl = document.getElementById('dl'),
      cp = document.getElementById('cp'), out = document.getElementById('out'),
      status = document.getElementById('status');
let resultName = 'result.md';

drop.addEventListener('click', () => fileEl.click());
fileEl.addEventListener('change', () => { if (fileEl.files[0]) fname.textContent = fileEl.files[0].name; });
['dragover','dragenter'].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.add('over'); }));
['dragleave','drop'].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', ev => {
  const f = ev.dataTransfer.files[0];
  if (f) { fileEl.files = ev.dataTransfer.files; fname.textContent = f.name; }
});

go.addEventListener('click', async () => {
  const fd = new FormData();
  if (fileEl.files[0]) fd.append('file', fileEl.files[0]);
  else if (urlEl.value.trim()) fd.append('url', urlEl.value.trim());
  else { status.textContent = '파일을 선택하거나 URL을 입력해 주세요.'; return; }
  go.disabled = true; dl.disabled = true; cp.disabled = true;
  status.textContent = '변환 중...';
  try {
    const r = await fetch('convert', { method: 'POST', body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || ('오류 ' + r.status));
    out.value = j.markdown || '';
    resultName = j.filename || 'result.md';
    status.textContent = '완료 — ' + resultName + ' (' + out.value.length.toLocaleString() + '자)';
    dl.disabled = cp.disabled = !out.value;
  } catch (e) {
    status.textContent = '실패: ' + e.message;
  } finally { go.disabled = false; }
});

dl.addEventListener('click', () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([out.value], { type: 'text/markdown' }));
  a.download = resultName; a.click(); URL.revokeObjectURL(a.href);
});
cp.addEventListener('click', async () => {
  try { await navigator.clipboard.writeText(out.value); status.textContent = '복사했어요.'; }
  catch (e) { out.select(); document.execCommand('copy'); status.textContent = '복사했어요.'; }
});
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return PAGE


@app.post("/convert")
async def convert(file: UploadFile | None = File(None), url: str | None = Form(None)):
    if url and url.strip():
        try:
            result = _md.convert_uri(url.strip())
        except Exception as exc:  # unsupported or unreachable URL
            raise HTTPException(status_code=400, detail=f"변환 실패: {exc}") from exc
        return {"filename": "webpage.md", "markdown": result.markdown or ""}

    if file is None or not file.filename:
        raise HTTPException(status_code=400, detail="파일이나 URL이 필요해요.")

    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="파일이 너무 커요. (최대 100MB)")

    suffix = Path(file.filename).suffix
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        result = _md.convert(tmp_path)
    except Exception as exc:  # unsupported format, corrupt file, ...
        raise HTTPException(status_code=400, detail=f"변환 실패: {exc}") from exc
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)

    out_name = Path(file.filename).stem + ".md"
    return {"filename": out_name, "markdown": result.markdown or ""}
