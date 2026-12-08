import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.infra.errors import InputError
from app.infra.sanitizer import extract_pdf_text, extract_upload, safe_filename
from tests.fakes import make_container


def make_pdf(pages: list[str]) -> bytes:
    """Build a minimal valid PDF whose pages each show one line of Helvetica text."""
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + i * 2} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    for i, text in enumerate(pages):
        page_id, content_id = 3 + i * 2, 4 + i * 2
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
            f"/Resources << /Font << /F1 {3 + n * 2} 0 R >> >> >>".encode()
        )
        stream = f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET".encode()
        objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
        assert page_id + 1 == content_id
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_pdf_pages_become_headed_sections():
    text = extract_pdf_text(
        make_pdf(["Helios replicates every key to three nodes.", "Second page talks about quorum."])
    )
    assert "## Page 1" in text and "three nodes" in text and "## Page 2" in text and "quorum" in text


def test_pdf_without_text_layer_is_rejected():
    with pytest.raises(InputError) as e:
        extract_pdf_text(make_pdf([""]))
    assert e.value.code == "ERR_PDF_NO_TEXT_LAYER"


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("evil.exe", b"MZ" + b"x" * 40, "ERR_UNSUPPORTED_MEDIA_TYPE"),
        ("fake.pdf", b"not a pdf at all, just text here", "ERR_UNSUPPORTED_MEDIA_TYPE"),
        ("latin.txt", "caf\xe9 ".encode("latin-1") * 10, "ERR_UNSUPPORTED_MEDIA_TYPE"),
        ("big.txt", b"a" * (2 * 1024 * 1024 + 1), "ERR_PAYLOAD_TOO_LARGE"),
        ("long.md", b"word " * 11_000, "ERR_PAYLOAD_TOO_LARGE"),
        ("tiny.md", b"hi", "ERR_VALIDATION_FAILED"),
    ],
)
def test_bad_uploads_are_rejected_with_the_right_code(name: str, data: bytes, code: str):
    with pytest.raises(InputError) as e:
        extract_upload(name, data)
    assert e.value.code == code


def test_filename_is_stripped_of_paths_and_control_chars():
    assert safe_filename("../../etc/pass\x00wd.md") == "passwd.md"
    assert extract_upload("notes.md", b"# Title\n\nSome body text for the document.")[0] == "notes.md"


def test_multipart_upload_through_the_api():
    container, _ = make_container(0.9)
    original, main.get_container = main.get_container, lambda: container
    try:
        client = TestClient(main.app)
        files = {
            "file": (
                "spec.md",
                b"# Spec\n\nHelios replicates every key to three nodes for durability.",
                "text/markdown",
            )
        }
        r = client.post("/api/ingest", files=files)
        assert r.status_code == 201 and r.json()["source"] == "spec.md" and r.json()["title"] == "Spec"
        bad = client.post("/api/ingest", files={"file": ("x.exe", b"MZ" * 30, "application/octet-stream")})
        assert bad.status_code == 415 and bad.json()["error"]["code"] == "ERR_UNSUPPORTED_MEDIA_TYPE"
        missing = client.post("/api/ingest", data={"title": "x"}, files={"other": ("a.md", b"x" * 30)})
        assert missing.status_code == 400
        notjson = client.post("/api/ingest", content=b"{oops", headers={"content-type": "application/json"})
        assert notjson.status_code == 400 and notjson.json()["error"]["code"] == "ERR_VALIDATION_FAILED"
    finally:
        main.get_container = original
