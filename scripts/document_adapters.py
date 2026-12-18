"""Local-only, opt-in document adapters. Never execute embedded document content."""
from email import policy
from email.parser import BytesParser
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

LIMIT = 8 * 1024 * 1024
MEDIA = {".mp3", ".wav", ".mp4", ".webm", ".m4a", ".ogg", ".flac", ".mov"}
IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
TEXT = {".py", ".js", ".ts", ".go", ".rs", ".java", ".c", ".cpp", ".ps1", ".sh", ".yaml",
        ".yml", ".toml", ".srt", ".vtt", ".log", ".jsonl", ".sql", ".xml"}


def checked(text):
    if len(text.encode()) > LIMIT:
        raise ValueError("Extracted text exceeds 8 MiB")
    return text


def xml_tree(data):
    xml = data.decode("utf-8-sig")
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml or "\0" in xml:
        raise ValueError("Unsupported XML declarations")
    try:
        return ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid Office document XML") from exc


def office(data, suffix):
    output = []
    with ZipFile(io.BytesIO(data)) as doc:
        if sum(m.file_size for m in doc.infolist() if m.filename.endswith(".xml")) > LIMIT:
            raise ValueError("Office XML exceeds 8 MiB")
        if suffix == ".docx":
            tree = xml_tree(doc.read("word/document.xml"))
            return "\n".join("".join(t.text or "" for t in p.iterfind(".//{*}t"))
                             for p in tree.iterfind(".//{*}p"))
        shared = []
        if suffix == ".xlsx" and "xl/sharedStrings.xml" in doc.namelist():
            tree = xml_tree(doc.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in node.iterfind(".//{*}t"))
                      for node in tree.iterfind(".//{*}si")]
        pattern = r"ppt/slides/slide(\d+)\.xml" if suffix == ".pptx" else r"xl/worksheets/sheet(\d+)\.xml"
        parts = sorted((int(m[1]), n) for n in doc.namelist() if (m := re.fullmatch(pattern, n)))
        total = 0
        for number, name in parts:
            tree = xml_tree(doc.read(name))
            if suffix == ".pptx":
                output.append(f"## Slide {number}")
                output.extend(t.text or "" for t in tree.iterfind(".//{*}t"))
            else:
                for cell in tree.iterfind(".//{*}c"):
                    value = cell.findtext("{*}v", "")
                    if cell.get("t") == "s":
                        if not value.isdecimal() or int(value) >= len(shared):
                            raise ValueError("Invalid shared string")
                        value = shared[int(value)]
                    if cell.get("t") == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iterfind(".//{*}t"))
                    line = f"Sheet {number}!{cell.get('r', '?')} {value}"
                    total += len(line)
                    if total > LIMIT:
                        raise ValueError("Worksheet exceeds extraction limit")
                    output.append(line)
    return checked("\n".join(output))


def run_adapter(program, args, data, directory):
    binary = shutil.which(program)
    if not binary or Path(binary).suffix.lower() in {".cmd", ".bat"}:
        raise ValueError(f"Install {program} locally or supply an extracted text file")
    try:
        result = subprocess.run([str(Path(binary).resolve()), *args], input=data, capture_output=True,
                                cwd=directory, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{program} timed out") from exc
    if result.returncode:
        raise ValueError(f"{program} could not extract this document")
    return checked(result.stdout.decode("utf-8", errors="replace"))


def extract(data, suffix):
    if suffix in TEXT:
        return data.decode("utf-8-sig")
    if suffix in {".docx", ".pptx", ".xlsx"}:
        return office(data, suffix)
    if suffix == ".eml":
        msg = BytesParser(policy=policy.default).parsebytes(data)
        body = msg.get_body(preferencelist=("plain",))
        if body is None:
            raise ValueError("Choose mail with a plain-text body")
        return checked(f"Subject: {msg.get('subject', '')}\nDate: {msg.get('date', '')}\n\n{body.get_content()}")
    with TemporaryDirectory() as temp:
        if suffix == ".pdf":
            (Path(temp) / "input.pdf").write_bytes(data)
            result = run_adapter("pdftotext", ["-enc", "UTF-8", "input.pdf", "-"], b"", temp)
            return checked("\n\n".join(f"## Page {i}\n{p.strip()}" for i, p in
                                      enumerate(result.split("\f"), 1) if p.strip()))
        if suffix in IMAGES:
            return run_adapter("tesseract", ["stdin", "stdout"], data, temp)
        if suffix in MEDIA:
            model = Path(os.environ.get("SECOND_BRAIN_WHISPER_MODEL", ""))
            if not model.is_absolute() or not model.is_file():
                raise ValueError("Set SECOND_BRAIN_WHISPER_MODEL to a local model or ingest .srt or .vtt")
            run_adapter("ffmpeg", ["-nostdin", "-protocol_whitelist", "pipe", "-i", "pipe:0",
                                   "-vn", "-ar", "16000", "-ac", "1", "-t", "3600", "clip.wav"], data, temp)
            run_adapter("whisper-cli", ["-m", str(model), "-f", "clip.wav", "-osrt", "-of", "transcript"], b"", temp)
            return checked((Path(temp) / "transcript.srt").read_text(encoding="utf-8"))
    raise ValueError("Unsupported file type. Supply a portable text snapshot.")
