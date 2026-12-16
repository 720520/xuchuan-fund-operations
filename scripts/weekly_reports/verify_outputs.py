"""Check delivered snapshots, file fingerprints, PDF size and extracted content."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from pypdf import PdfReader

from app.weekly_reports.schemas import PreviewSnapshot


def verify(output):
    manifest = json.loads((output / "render-validation.json").read_text())
    results = []
    for report in manifest["reports"]:
        folder, name = Path(report["folder"]), report["name"]
        snapshot = (folder / f"{name}.json").read_bytes()
        assert hashlib.sha256(snapshot).hexdigest() == report["snapshot_sha256"]
        PreviewSnapshot.model_validate_json(snapshot)
        for kind, expected in report["hashes"].items():
            assert hashlib.sha256((folder / f"{name}.{kind}").read_bytes()).hexdigest() == expected
        pdf = PdfReader(folder / f"{name}.pdf")
        assert len(pdf.pages) == (2 if report["stress"] else 1)
        contents = []
        for page in pdf.pages:
            assert abs(float(page.mediabox.width) - 595.28) < 1
            assert abs(float(page.mediabox.height) - 841.89) < 1
            text = page.extract_text()
            assert len(text.strip()) > 100 and "\ufffd" not in text
            contents.append(text)
        all_text = "\n".join(contents)
        assert "样张说明" in all_text and "产品条款" in all_text
        assert "2026/11/27" in all_text
        if report["stress"]:
            for i in range(1, 17):
                # Chromium's CJK ToUnicode map may use an equivalent radical for 长.
                assert f"文案测试{i}。" in re.sub(r"\s+", "", all_text)
        results.append({"name": name, "pages": len(pdf.pages), "a4": True, "content_and_hashes": "passed"})
    (output / "pdf-validation.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    (output / "排版数据契约.schema.json").write_text(json.dumps(PreviewSnapshot.model_json_schema(), ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    verify(parser.parse_args().output)
