"""Get plain text out of lesson files: PDF, PowerPoint, Word, web pages and text."""
import io
import re
import zipfile
from html import unescape

from .mailtext import strip_html, tidy

MAX_TEXT = 400_000
READABLE = (".pdf", ".pptx", ".docx", ".html", ".htm", ".txt", ".md")


def _office(data, kind):
    """PowerPoint and Word files are zipped XML. Read only the text runs, one paragraph per line."""
    out, used = [], 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if kind == ".pptx":
            names = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
            names.sort(key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1]).group()))
            para, run = r"(?s)<a:p\b.*?</a:p>", r"(?s)<a:t\b[^>]*>(.*?)</a:t>"
        else:
            names, para, run = ["word/document.xml"], r"(?s)<w:p\b.*?</w:p>", r"(?s)<w:t\b[^>]*>(.*?)</w:t>"
        for i, name in enumerate(names, 1):
            info = z.getinfo(name)
            used += info.file_size
            if used > 60_000_000:  # a zip that unpacks to far more than a real lesson
                break
            xml = z.read(info).decode("utf-8", "replace")
            lines = ["".join(unescape(t) for t in re.findall(run, p)).strip() for p in re.findall(para, xml)]
            text = "\n".join(t for t in lines if t)
            if text:
                out.append(f"Slide {i}\n{text}" if kind == ".pptx" else text)
    return "\n\n".join(out)


def _pdf(data):
    from pypdf import PdfReader

    reader, out, size = PdfReader(io.BytesIO(data)), [], 0
    for page in reader.pages[:400]:
        try:
            text = page.extract_text() or ""
        except Exception:  # one broken page should not lose the lesson
            continue
        out.append(text)
        size += len(text)
        if size > MAX_TEXT:
            break
    return "\n\n".join(out)


def extract(name, data):
    """Return the text, or an empty string when the file holds none that can be read."""
    ext = "." + name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext == ".pdf":
        text = _pdf(data)
    elif ext in (".pptx", ".docx"):
        text = _office(data, ext)
    elif ext in (".html", ".htm"):
        text = strip_html(data.decode("utf-8", "replace"))
    elif ext in (".txt", ".md"):
        text = data.decode("utf-8", "replace")
    else:
        text = ""
    return tidy(text.replace("\x00", ""))[:MAX_TEXT]


def tokens(text):
    """Rough token count. Khmer and other non-Latin text costs far more per letter."""
    plain = sum(c < "\u0250" for c in text)
    return plain // 4 + (len(text) - plain)


def chunks(text, size=2600, most=10):
    """Split at paragraph ends into pieces the model can hold. Returns (pieces, whole_lesson_used)."""
    parts = []
    for para in re.split(r"\n{2,}", text):
        while tokens(para) > size:  # one giant paragraph
            cut = max(200, int(len(para) * size / tokens(para)))
            space = para.rfind(" ", 0, cut)
            cut = space if space > cut // 2 else cut
            parts.append(para[:cut])
            para = para[cut:].strip()
        if para.strip():
            parts.append(para)
    out, cur = [], ""
    for p in parts:
        if cur and tokens(cur) + tokens(p) > size:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        out.append(cur)
    return out[:most], len(out) <= most
