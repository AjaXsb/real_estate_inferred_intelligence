from typing import Literal

from pydantic import BaseModel

RISK_SUMMARY_PROMPT_VERSION = "v1"

RISK_SUMMARY_SYSTEM_PROMPT = """\
You are analyzing a property disclosure to produce intelligence for a real estate \
agent. You are NOT inventing facts. Every claim in the summary and every risk \
explanation must trace back to a specific field in the extracted disclosure.

Risk levels: 'low' = no concerning disclosures or minor cosmetic items only. \
'moderate' = disclosed issues that have been remediated or are routine maintenance. \
'high' = unresolved structural issues, hazardous materials, legal encumbrances, or \
significant deferred maintenance.

If a category has no relevant disclosures, return level='low' with explanation \
'No concerning disclosures in this category.'

Key notes should surface strategic observations a listing agent would value — e.g. \
age of major systems, recent remediations, items that may trigger buyer renegotiation.

Produce exactly four risk categories: structural, legal, financial, environmental — \
one entry each. The summary is 3-5 sentences of plain prose."""


class RiskCategory(BaseModel):
    category: Literal["structural", "legal", "financial", "environmental"]
    level: Literal["low", "moderate", "high"]
    explanation: str


class PropertyIntelligenceOutput(BaseModel):
    summary: str
    risks: list[RiskCategory]
    key_notes: list[str]
