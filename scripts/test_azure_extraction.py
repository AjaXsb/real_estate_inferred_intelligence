"""Standalone Azure adapter test + documentation.

Runs AzureDisclosureExtractor directly on the sample disclosure and prints the
six checkbox fields that the Gemini path systematically inverted (step 2.6).
All six must read "Yes". A "No"/null means the selection-mark -> label spatial
pairing in src/llm/extractors/azure.py needs debugging.

Usage:
    python scripts/test_azure_extraction.py
Requires AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and _KEY in .env.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.llm.extractors.azure import AzureDisclosureExtractor  # noqa: E402

SAMPLE = Path(__file__).resolve().parents[1] / "src" / "sample_docs" / "sellers disclosure.pdf"

# (section_number, key-prefix to match, expected value)
CHECKS = [
    (3, "septic systems functioning", "Yes"),
    (10, "is the plumbing system in operating", "Yes"),
    (13, "are gutters and downspouts", "Yes"),
    (15, "is a carbon monoxide alarm", "Yes"),
    (17, "any fireplaces", "Yes"),
    (17, "are they in working", "Yes"),
]


def _find(sections, section_number, key_prefix):
    for sec in sections:
        if sec.section_number == section_number:
            for f in sec.fields:
                if f.key.lower().startswith(key_prefix.lower()):
                    return f.value
    return "<field not found>"


async def main() -> int:
    pdf_bytes = SAMPLE.read_bytes()
    extraction = await AzureDisclosureExtractor().extract(pdf_bytes)

    print(f"provider: azure-doc-intel-prebuilt-layout")
    print(f"seller:   {extraction.seller_name}")
    print(f"address:  {extraction.property_address}")
    print(f"sections: {len(extraction.sections)}\n")

    all_pass = True
    for section_number, key_prefix, expected in CHECKS:
        got = _find(extraction.sections, section_number, key_prefix)
        ok = got == expected
        all_pass &= ok
        print(f"  s{section_number:>2} {key_prefix[:34]:35} expect={expected:5} got={str(got)!r:18} {'OK' if ok else 'FAIL'}")

    print("\n>>> ALL SIX CHECKBOXES PASS" if all_pass else "\n>>> SOME FAILED — debug spatial pairing")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
