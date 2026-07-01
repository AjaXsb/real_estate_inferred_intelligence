import logging

from google.genai import types

from src.llm.client import TEXT_MODEL, VISION_MODEL, client
from src.llm.pdf_to_images import pdf_to_image_bytes
from src.llm.prompts.contract import (
    CONTRACT_EXTRACTION_SYSTEM_PROMPT,
    ContractExtraction,
)
from src.llm.prompts.disclosure import (
    DISCLOSURE_EXTRACTION_SYSTEM_PROMPT,
    DisclosureExtraction,
)
from src.llm.prompts.loan_proof import (
    LOAN_PROOF_EXTRACTION_SYSTEM_PROMPT,
    LoanProofExtraction,
)

logger = logging.getLogger(__name__)


class GeminiExtractionError(Exception):
    """Gemini vision extraction failed after a retry."""


class GeminiDisclosureExtractor:
    """Vision-LLM extractor. Fallback provider as of step 2.7.

    Known limitation (step 2.6): unreliable on bulk Yes/No checkbox rows even
    with thinking + temperature=0. Kept as a runtime fallback for when the
    primary (Azure) provider is unavailable.
    """

    provider_name = "gemini-2.5-flash"

    async def _generate_with_one_retry(self, **kwargs):
        try:
            return await client.aio.models.generate_content(**kwargs)
        except Exception:
            logger.exception("Gemini extraction failed, retrying once")
            try:
                return await client.aio.models.generate_content(**kwargs)
            except Exception as exc:
                logger.exception("Gemini extraction failed after retry")
                raise GeminiExtractionError(str(exc)) from exc

    async def _extract(self, pdf_bytes: bytes, system_prompt: str, schema, instruction: str):
        image_parts = [
            types.Part.from_bytes(data=img, mime_type="image/png")
            for img in pdf_to_image_bytes(pdf_bytes)
        ]
        response = await self._generate_with_one_retry(
            model=VISION_MODEL,
            contents=[*image_parts, instruction],
            config={
                "system_instruction": system_prompt,
                "response_mime_type": "application/json",
                "response_schema": schema,
                "temperature": 0,
                "thinking_config": types.ThinkingConfig(thinking_budget=-1),
            },
        )
        return response.parsed

    async def extract_disclosure(self, pdf_bytes: bytes) -> DisclosureExtraction:
        return await self._extract(
            pdf_bytes,
            DISCLOSURE_EXTRACTION_SYSTEM_PROMPT,
            DisclosureExtraction,
            "Extract the disclosure data from the pages above.",
        )

    async def extract_contract(self, pdf_bytes: bytes) -> ContractExtraction:
        return await self._extract(
            pdf_bytes,
            CONTRACT_EXTRACTION_SYSTEM_PROMPT,
            ContractExtraction,
            "Extract the purchase contract data from the pages above.",
        )

    async def extract_loan_proof(self, pdf_bytes: bytes) -> LoanProofExtraction:
        return await self._extract(
            pdf_bytes,
            LOAN_PROOF_EXTRACTION_SYSTEM_PROMPT,
            LoanProofExtraction,
            "Extract the loan proof letter data from the pages above.",
        )
