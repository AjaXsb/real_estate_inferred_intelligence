from typing import Protocol

from src.llm.prompts.contract import ContractExtraction
from src.llm.prompts.disclosure import DisclosureExtraction
from src.llm.prompts.loan_proof import LoanProofExtraction


class Extractor(Protocol):
    # Written into documents.extraction_model so the audit trail records which
    # provider actually produced the extraction.
    provider_name: str

    async def extract_disclosure(self, pdf_bytes: bytes) -> DisclosureExtraction: ...
    async def extract_contract(self, pdf_bytes: bytes) -> ContractExtraction: ...
    async def extract_loan_proof(self, pdf_bytes: bytes) -> LoanProofExtraction: ...


# Back-compat alias (step 2.7 named the disclosure-only protocol DisclosureExtractor).
DisclosureExtractor = Extractor
