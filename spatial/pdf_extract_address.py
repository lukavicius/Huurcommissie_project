import re
import csv
from pathlib import Path
from pypdf import PdfReader
from tqdm import tqdm

# --- CONFIGURATION ---
#PDF_DIR = Path(r"C:\Users\elena\Societal Challenge\partialData")  
PDF_DIR = Path(r"C:\Users\elena\Downloads\20260709_OR_gefilterd_pim\20260709_OR_gefilterd_pim")  
OUTPUT_CSV = Path(r"C:\Users\elena\Societal Challenge\huurcommissie_locations.csv")

# Step 1: Locate the Dutch postcode and city inside the Woonruimte snippet
POSTCODE_CITY_PATTERN = re.compile(
    r"(?P<postcode>[1-9][0-9]{3}\s?[A-Za-z]{2})\s*,?\s*"
    r"(?P<city>[A-Za-zÀ-ÿ'’\-\s]+?)(?=\s*(?:\n|\r|$|Verzoeker|Verweerder|Zaaknummer))",
    re.IGNORECASE,
)

# Step 2: Split "street + house_number" at the first standalone house number
# Handles: "Van der Pekstraat 44 B Kamer D 3021", "Plein 1945 12 (2hg)", "1e van der Kunstraat 175 N 20"
STREET_NUMBER_SPLIT = re.compile(
    r"^(?P<street>(?:(?:19\d{2}|20\d{2}|\d{1,2}\s+Mei)\s+)?\D+?)\s+"
    r"(?P<house_number>\d.*)$"
)


def parse_single_pdf(pdf_path: Path) -> dict:
    result = {
        "filename": pdf_path.name,
        "status": "not_found",
        "street": "",
        "house_number": "",
        "postcode_raw": "",
        "postcode_clean": "",
        "city": "",
        "raw_woonruimte_snippet": "",
    }

    try:
        if pdf_path.stat().st_size == 0:
            result["status"] = "empty_file_0_bytes"
            return result

        reader = PdfReader(str(pdf_path), strict=False)
        if len(reader.pages) == 0:
            result["status"] = "empty_pdf"
            return result

        text = reader.pages[0].extract_text() or ""
        if "woonruimte" not in text.lower() and len(reader.pages) > 1:
            text += "\n" + (reader.pages[1].extract_text() or "")

        if not text.strip():
            result["status"] = "needs_ocr"
            return result

        text = text.replace("\xa0", " ")

        idx = text.lower().find("woonruimte")
        if idx == -1:
            return result

        window = text[idx + len("woonruimte") : idx + len("woonruimte") + 220]
        # Strip leading colon/whitespace
        window_clean = re.sub(r"^\s*:?\s*", "", window)

        pc_match = POSTCODE_CITY_PATTERN.search(window_clean)
        if pc_match:
            pc_raw = pc_match.group("postcode").strip()
            pc_clean = re.sub(r"\s+", "", pc_raw).upper()
            city = " ".join(pc_match.group("city").split())

            # Everything before the postcode is "street + house_number"
            before_pc = " ".join(window_clean[: pc_match.start()].rstrip(" ,").split())
            sn_match = STREET_NUMBER_SPLIT.match(before_pc)

            if sn_match:
                street = sn_match.group("street").strip()
                house_number = sn_match.group("house_number").strip()
            else:
                # Fallback if street/number split is unusual, still preserves full postcode & city
                street = before_pc
                house_number = ""

            result.update({
                "status": "parsed",
                "street": street,
                "house_number": house_number,
                "postcode_raw": pc_raw,
                "postcode_clean": pc_clean,
                "city": city,
                "raw_woonruimte_snippet": " ".join(window_clean[:120].split()),
            })
        else:
            result["status"] = "unparsed_snippet"
            result["raw_woonruimte_snippet"] = " ".join(window_clean[:120].split())

    except Exception as exc:
        result["status"] = f"error: {type(exc).__name__}"

    return result


def main():
    pdf_files = list(PDF_DIR.rglob("*.pdf"))
    print(f"Found {len(pdf_files):,} PDF files.")

    fieldnames = [
        "filename",
        "status",
        "street",
        "house_number",
        "postcode_raw",
        "postcode_clean",
        "city",
        "raw_woonruimte_snippet",
    ]

    counts = {"parsed": 0, "unparsed_snippet": 0, "not_found": 0, "needs_ocr": 0, "other": 0}

    with open(OUTPUT_CSV, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        for pdf_path in tqdm(pdf_files, desc="Extracting"):
            row = parse_single_pdf(pdf_path)
            writer.writerow(row)
            st = row["status"]
            counts[st if st in counts else "other"] += 1

    print("\n--- Extraction Summary ---")
    for k, v in counts.items():
        print(f"{k:18s}: {v:,}")


if __name__ == "__main__":
    main()