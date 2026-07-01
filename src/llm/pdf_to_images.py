import fitz  # PyMuPDF


def pdf_to_image_bytes(pdf_bytes: bytes, dpi: int = 200) -> list[bytes]:
    """Render each PDF page to raw PNG bytes for the Gemini vision API.

    200 DPI: 110 did not resolve the ☒ vs ☐ checkbox glyphs cleanly, causing
    systematic Yes/No inversion. Token cost ~doubles, still well inside the
    free-tier TPM ceiling.
    """
    images: list[bytes] = []
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            images.append(pix.tobytes("png"))
    return images
