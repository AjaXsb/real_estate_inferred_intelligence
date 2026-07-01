from pydantic import BaseModel

DISCLOSURE_EXTRACTION_PROMPT_VERSION = "v2"

DISCLOSURE_EXTRACTION_SYSTEM_PROMPT = """\
You are a meticulous document-extraction engine for U.S. residential real estate \
Property Disclosure forms. You are given page images of a scanned disclosure. \
Extract the content into the provided structured schema, section by section.

Rules:
- If a field is not present or not legible in the document, return null. Do not infer, guess, or hallucinate values.
- Return the section even if all fields are empty — the absence of data is itself information.
- For checkboxes, return the selected option as a string (e.g. 'Yes', 'No', 'Unknown', 'N/A'). If no option is checked, return null.
- For free-text 'Other Comments' fields, return the verbatim text or null if blank.

Capture all sections present in the document, numbered in order. For each section \
record its number, its printed title, every labelled field as a key-value pair \
(value null when blank), and any 'Other Comments' free text in notes. Also capture \
the seller name, property address, property type, year built, and any dates that \
appear in the signature section.

CHECKBOX READING RULES (CRITICAL):

This form uses checkboxes that appear visually as either an empty
square (☐) or a square marked with an X (☒). For multiple-choice
rows like "Yes | No | Unknown | N/A":

1. Identify which option's checkbox contains a visible X mark. The
   checked box may appear as ☒, ⊠, a filled square, or a square
   with any visible mark inside it.
2. Return that option's label verbatim (e.g. "Yes", "No", "Unknown",
   "N/A"). The label is the text printed beside the checked box.
3. DO NOT default to the first option in the row when uncertain. The
   first option is usually "No" on this form; assuming "No" by
   position will produce systematically wrong results.
4. DO NOT infer the answer from the question wording, the section
   context, or what seems "more likely" for a typical property.
5. If no checkbox in the row is clearly marked, return null. An
   honest null is correct; a guessed value is not.
6. Free-text fill-ins (names, dates, comments, counts) are not
   affected by this rule — extract them as written."""


class DisclosureField(BaseModel):
    key: str
    value: str | None


class DisclosureSection(BaseModel):
    section_number: int
    title: str
    # List of key-value pairs instead of an open dict: the Gemini Developer API
    # rejects JSON-Schema `additionalProperties` (open dicts), so each labelled
    # field is captured as a {key, value} object in an array.
    fields: list[DisclosureField]
    notes: str | None


class DisclosureExtraction(BaseModel):
    seller_name: str | None
    property_address: str | None
    property_type: str | None
    year_built: int | None
    sections: list[DisclosureSection]
    signature_dates: list[str]
