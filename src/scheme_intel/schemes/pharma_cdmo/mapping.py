"""
Pharma CDMO, CRDMO & CMO Keywords, Entities, Company Mappings, and Event Taxonomy.
"""
from __future__ import annotations

from typing import Dict, List

PHARMA_CDMO_KEYWORDS: List[str] = [
    "pharma cdmo",
    "cdmo",
    "crdmo",
    "cmo",
    "biosecure act",
    "biosecure",
    "omb bcc",
    "wuxi apptec",
    "wuxi biologics",
    "wuxi xdc",
    "china+1",
    "peptides",
    "spps peptide",
    "glp-1",
    "adc",
    "antibody drug conjugate",
    "oligonucleotide",
    "biologics",
    "usfda",
    "eir",
    "form 483",
    "warning letter",
    "eu-gmp",
    "uk-mhra",
    "health canada",
    "ksm",
    "bulk drug",
    "backward integration",
    "india-us interim pact",
    "india-uk ceta",
    "india-canada cepa",
    "india-eu fta",
    "section 232",
    "commissioning",
    "cgmp-4",
]

PHARMA_CDMO_ENTITIES: List[str] = [
    "Department of Pharmaceuticals",
    "USFDA",
    "UK-MHRA",
    "EMA",
    "Health Canada",
    "OMB",
    "Pentagon",
    "Anthem Biosciences",
    "Sai Life Sciences",
    "Acutaas Chemicals",
    "Ami Organics",
    "Laurus Labs",
    "Neuland Laboratories",
    "Divi's Laboratories",
    "Blue Jet Healthcare",
    "Innova Captab",
    "Syngene International",
    "Navin Fluorine International",
    "Senores Pharmaceuticals",
    "Gland Pharma",
    "Windlas Biotech",
    "Akums Drugs & Pharmaceuticals",
]

PHARMA_CDMO_COMPANY_MAPPINGS: Dict[str, List[str]] = {
    "Anthem Biosciences": ["anthem", "anthem bio", "anthem biosciences"],
    "Sai Life Sciences": ["sai life", "sai life sciences", "sailife"],
    "Acutaas Chemicals": ["acutaas", "acutaas chemicals", "ami organics", "amiorg"],
    "Laurus Labs": ["laurus", "laurus labs"],
    "Neuland Laboratories": ["neuland", "neuland labs", "neuland laboratories"],
    "Divi's Laboratories": ["divi's", "divis", "divis labs", "divi's laboratories"],
    "Blue Jet Healthcare": ["blue jet", "blue jet healthcare"],
    "Innova Captab": ["innova", "innova captab"],
    "Syngene International": ["syngene", "syngene international"],
    "Navin Fluorine International": ["navin fluorine", "navin", "nfil"],
    "Senores Pharmaceuticals": ["senores", "senores pharma", "senores pharmaceuticals"],
    "Gland Pharma": ["gland", "gland pharma"],
    "Windlas Biotech": ["windlas", "windlas biotech"],
    "Akums Drugs & Pharmaceuticals": ["akums", "akums drugs", "akums pharma"],
}

PHARMA_CDMO_EVENT_TAXONOMY: List[str] = [
    "BIOSECURE_POLICY",
    "TRADE_AGREEMENT",
    "BUDGET_KSM_SCHEME",
    "USFDA_INSPECTION_EIR",
    "REGULATORY_APPROVAL",
    "PLANT_COMMISSIONING",
    "CAPACITY_EXPANSION",
    "CDMO_CONTRACT_WIN",
    "NICHE_MODALITY_LAUNCH",
    "QUARTERLY_RESULTS",
    "GUIDANCE_UPDATE",
    "PROMOTER_STAKE_CHANGE",
]

COMPANY_KEYWORDS = PHARMA_CDMO_COMPANY_MAPPINGS
