import argparse
import json
from pathlib import Path

import requests


def main() -> None:
    parser = argparse.ArgumentParser(description="Send a PDF to MinerU FastAPI.")
    parser.add_argument("pdf", help="Path to a local PDF file")
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8000/file_parse",
        help="MinerU API endpoint",
    )
    parser.add_argument(
        "--backend",
        default="hybrid-auto-engine",
        help="MinerU backend, for example hybrid-auto-engine or pipeline",
    )
    parser.add_argument("--lang", default="ch", help="OCR language")
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        raise SystemExit(f"PDF not found: {pdf_path}")

    session = requests.Session()
    session.trust_env = False

    with pdf_path.open("rb") as f:
        response = session.post(
            args.url,
            files={"files": (pdf_path.name, f, "application/pdf")},
            data={
                "backend": args.backend,
                "lang_list": args.lang,
                "parse_method": "auto",
                "formula_enable": "true",
                "table_enable": "true",
                "return_md": "true",
                "return_middle_json": "false",
                "return_model_output": "false",
                "return_content_list": "false",
                "return_images": "false",
                "response_format_zip": "false",
            },
            timeout=1800,
        )

    response.raise_for_status()
    print(json.dumps(response.json(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
